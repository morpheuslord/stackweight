"""Instances behind a balancer, one request at a time.

The referee for scaling and for how requests are handed out. As :mod:`support.shape_simulator` it
shares nothing with the load model: an instance is a CPU that requests share, a balancer picks one
of those it knows, and an instance is launched, joins, drains, dies or is found dead at the moment
the platform's documentation gives. Everything reported is counted. Who decides how many instances
there are is in :mod:`support.autoscalers`.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from support.shape_simulator import Counted, Cpu, Places, Program, World

__all__ = ["Balancer", "Fleet", "Machine", "Served"]

type Rate = Callable[[float], float]


@dataclass(eq=False)
class Machine:
    """One instance.

    Attributes:
        cpu: Its CPU; the requests on it share it.
        zone: Where it is.
        launched: When it was asked for, and paid from.
        runs: When its program started; None while it starts.
        joined: When the balancer first gave it requests.
        state: ``pending`` (a pod without a node), ``starting``, ``serving``, ``leaving``, ``gone``.
        dead: It no longer answers, whether or not anybody noticed.
        spot: The provider may take it back.
        open: Requests on it.
        taken: Requests it got so far.
        held: Memory of the requests on it, in MiB.
        gained: What a balancer that weighs has put on its account since its last turn.
    """

    cpu: Cpu
    zone: str
    launched: float
    runs: float | None = None
    joined: float | None = None
    state: str = "starting"
    dead: bool = False
    spot: bool = False
    open: int = 0
    taken: int = 0
    held: float = 0.0
    gained: float = 0.0


@dataclass
class Balancer:
    """How requests are handed out.

    Attributes:
        how: ``random``, ``round_robin``, ``least_requests`` or ``two_choices``.
        twice: The two of ``two_choices`` may be the same instance, as each is drawn from all of
            them. So do HAProxy (``get_server_rnd`` in ``src/backend.c``) and Envoy
            (``unweightedHostPickNChoices``); NGINX draws until it has two.
        nodes: Balancer nodes, each with its own turn.
        sticky: Seconds a client keeps coming on average, and stays with its instance.
        clients_every: Requests a client sends a second.
        slow_start: Seconds over which a new instance's share grows from nothing.
        cross_zone: Without it a zone's share stays in the zone and every zone gets as much.
        checks_every: Seconds between two health checks. A new target of AWS "must pass one health
            check to be considered healthy", whatever its healthy threshold, so it gets requests
            from the first check that finds it running.
        fails_after: Failed checks in a row until an instance gets no more requests.
        timeout: Seconds a check of a dead instance waits before it counts as failed.
        drain: Seconds a leaving instance may finish what it has.
    """

    how: str = "random"
    twice: bool = False
    nodes: int = 1
    sticky: float = 0.0
    clients_every: float = 0.05
    slow_start: float = 0.0
    cross_zone: bool = True
    checks_every: float = 0.0
    fails_after: int = 2
    timeout: float = 0.0
    drain: float = 30.0
    turns: list[deque[Machine]] = field(default_factory=list)
    clients: list[tuple[float, Machine | None]] = field(default_factory=list)

    def next_check(self, world: World, checks: int = 1) -> float:
        """Return the seconds until so many checks from now, at a random point between two."""
        return (world.random.random() + checks - 1) * self.checks_every

    def pick(self, world: World, known: list[Machine], zones: tuple[str, ...]) -> Machine | None:
        """Choose the instance for one request."""
        if not known:
            return None
        if self.sticky:
            return self._of_client(world, known, zones)
        return self._any(world, known, zones)

    def _any(self, world: World, known: list[Machine], zones: tuple[str, ...]) -> Machine | None:
        dice = world.random
        if not self.cross_zone:
            zone = dice.choice([z for z in zones if any(m.zone == z for m in known)])
            known = [m for m in known if m.zone == zone]
        if self.slow_start:
            shares = [
                min(1.0, max(0.01, (world.now - (m.joined or 0.0)) / self.slow_start))
                for m in known
            ]
            if min(shares) < 1:
                if self.how == "round_robin":
                    return self._weighted(known, shares)
                return dice.choices(known, shares)[0]
        if self.how == "round_robin":
            return self._in_turn(dice.randrange(self.nodes) if self.nodes > 1 else 0, known)
        if self.how == "least_requests":
            least = min(m.open for m in known)
            return dice.choice([m for m in known if m.open == least])
        if self.how == "two_choices" and len(known) > 1:
            two = dice.choices(known, k=2) if self.twice else dice.sample(known, 2)
            return min(two, key=lambda m: m.open)
        return dice.choice(known)

    def _weighted(self, known: list[Machine], shares: list[float]) -> Machine:
        """Take turns in which each has its share, those with more spread out between the others.

        So NGINX does it (``ngx_http_upstream_get_peer``: everybody gains its weight, the first is
        picked and gives back the sum of all), and HAProxy much alike (``src/lb_fwrr.c``). Measured
        on both with ``tools/realism/balancers.py``.
        """
        for machine, share in zip(known, shares, strict=True):
            machine.gained += share
        first = max(known, key=lambda m: m.gained)
        first.gained -= sum(shares)
        return first

    def _in_turn(self, node: int, known: list[Machine]) -> Machine:
        while len(self.turns) <= node:
            self.turns.append(deque())
        turn = self.turns[node]
        if len(turn) != len(known) or any(m not in known for m in turn):
            kept = [m for m in turn if m in known]
            turn = self.turns[node] = deque([*kept, *(m for m in known if m not in kept)])
        turn.rotate(-1)
        return turn[-1]

    def _of_client(
        self, world: World, known: list[Machine], zones: tuple[str, ...]
    ) -> Machine | None:
        """Pick a client, which is there for a while and then replaced by another.

        AWS "resets the expiry of the cookies it generates after every request"
        (https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html),
        so a client that keeps coming stays with its instance until its session ends. Sessions end
        at random, after ``sticky`` seconds on average.
        """
        dice = world.random
        if not self.clients:
            self.clients = [
                (world.now + dice.expovariate(1 / self.sticky), None) for _ in range(400)
            ]
        n = dice.randrange(len(self.clients))
        ends, machine = self.clients[n]
        if world.now > ends:
            ends, machine = world.now + dice.expovariate(1 / self.sticky), None
        if machine is None or machine not in known:
            machine = self._any(world, known, zones)
            self.clients[n] = (ends, machine)
        return machine


@dataclass
class Served:
    """What a fleet did over a run.

    Attributes:
        counts: ``(time, instances that get requests)`` at each change.
        paid: Instance-seconds paid for.
        failed_at: When requests failed.
        came_at: When requests came.
    """

    counts: list[tuple[float, float]] = field(default_factory=list)
    paid: float = 0.0
    failed_at: list[float] = field(default_factory=list)
    came_at: list[float] = field(default_factory=list)


class Fleet:
    """A group of equal instances and the requests it gets."""

    def __init__(
        self,
        world: World,
        *,
        count: int,
        cores: float,
        work: float,
        quota: float | None = None,
        host_cores: float = 4,
        ready_after: float = 0.0,
        waiting: int = 50,
        wait: float = 0.0,
        memory: float = 0.0,
        zones: tuple[str, ...] = ("a",),
        places: tuple[str, ...] = (),
        balancer: Balancer | None = None,
        spread: float = 1.0,
        spot: float = 0.0,
        queue: int = 0,
        in_order: bool = False,
    ) -> None:
        """Describe the group; ``count`` instances serve from the start.

        Args:
            world: The clock.
            count: Instances at the start.
            cores: CPUs one instance may use on average.
            work: CPU seconds of a request.
            quota: The CPU limit of a container; it then runs on ``host_cores`` in slices.
            host_cores: CPUs of the machine below a container.
            ready_after: Seconds from launch until the program answers.
            waiting: Requests that may wait at one instance.
            wait: Seconds a request waits for others, without using the CPU.
            memory: MiB a request holds.
            zones: The zones the group balances its instances over.
            places: The zone of each first instance, when they are uneven.
            balancer: How requests are handed out.
            spread: Standard deviation of the work over its average.
            spot: Share of the instances that may be taken back.
            queue: Messages an instance works on at once, when they come from a queue.
            in_order: One request after the other, as an event loop does.
        """
        self.world, self.cores, self.work, self.quota = world, cores, work, quota
        self.host_cores, self.ready_after, self.waiting = host_cores, ready_after, waiting
        self.wait, self.memory, self.spread, self.spot = wait, memory, spread, spot
        self.zones = zones
        # One of its own: a turn that two groups share starts again whenever the other one gets a
        # request, and the clients of an earlier run would come from its future.
        self.balancer = replace(balancer or Balancer(), turns=[], clients=[])
        self.machines: list[Machine] = []
        self.known: list[Machine] = []
        """Instances the balancer sends requests to."""
        self.served = Served()
        self.requests = 0
        self.queue = Places(world, count * queue) if queue else None
        self.each = queue
        self.in_order = in_order
        self.lines: dict[int, Places] = {}
        self.place: Callable[[Machine], bool] = lambda _: True
        """Finds a node for a pod; False when it has to wait for one."""
        self.left: Callable[[Machine], None] = lambda _: None
        self.pending: list[Machine] = []
        for n in range(count):
            machine = self._new(places[n] if places else "")
            machine.launched = -1e6
            machine.runs = machine.joined = -1e6
            machine.state = "serving"
            self.known.append(machine)
        self._note()

    # Instances

    @property
    def desired(self) -> int:
        """Instances there or on their way; a dead one counts until that is noticed."""
        return sum(m.state in ("pending", "starting", "serving") for m in self.machines)

    def _note(self) -> None:
        there = sum(not m.dead for m in self.known)
        if not self.served.counts or self.served.counts[-1][1] != there:
            self.served.counts.append((self.world.now, there))

    def _new(self, zone: str = "") -> Machine:
        cpu = (
            Cpu(self.world, self.cores)
            if self.quota is None
            else Cpu(self.world, self.host_cores, self.quota * 0.1)
        )
        cpu._since, cpu._round = self.world.now, int(self.world.now / cpu.period + 1e-9)
        here = [m.zone for m in self.machines if m.state in ("starting", "serving") and not m.dead]
        zone = zone or min(self.zones, key=here.count)
        spots = sum(m.spot for m in self.machines if m.state != "gone")
        there = sum(m.state != "gone" for m in self.machines) + 1
        machine = Machine(cpu, zone, self.world.now, spot=spots < round(self.spot * there))
        self.machines.append(machine)
        return machine

    def launch(self, count: int, ready_after: float | None = None) -> None:
        """Start more instances."""
        for _ in range(count):
            machine = self._new()
            machine.state = "pending"
            if self.place(machine):
                self.start(machine, ready_after)
            else:
                self.pending.append(machine)

    def start(self, machine: Machine, ready_after: float | None = None) -> None:
        """Start an instance that has a place to run."""
        machine.state = "starting"
        takes = self.ready_after if ready_after is None else ready_after

        def runs() -> None:
            if machine.state != "starting" or machine.dead:
                return
            machine.runs = self.world.now
            self.world.at(self.world.now + self.balancer.next_check(self.world), joins)

        def joins() -> None:
            if machine.state != "starting" or machine.dead:
                return
            machine.state, machine.joined = "serving", self.world.now
            self.known.append(machine)
            if self.queue is not None:
                self.queue.add(self.each)
            self._note()

        self.world.at(self.world.now + takes, runs)

    def remove(self, count: int) -> None:
        """Take instances away, those that do not serve yet first."""
        order = {"pending": 0, "starting": 1, "serving": 2}
        there = [m for m in self.machines if m.state in order and not m.dead]
        crowded = [m.zone for m in there]
        there.sort(key=lambda m: (order[m.state], -crowded.count(m.zone), -m.launched))
        for machine in there[:count]:
            if machine in self.pending:
                self.pending.remove(machine)
                machine.state = "gone"
                continue
            self._leave(machine)
        self._note()

    def _leave(self, machine: Machine) -> None:
        began = machine.state
        machine.state = "leaving"
        if machine in self.known:
            self.known.remove(machine)
            if self.queue is not None:
                self.queue.count -= self.each
        ends = self.world.now + (self.balancer.drain if began == "serving" else 0.0)

        def look() -> None:
            if machine.state != "leaving":
                return
            if machine.open and self.world.now < ends:
                self.world.at(min(self.world.now + 1.0, ends), look)
                return
            machine.dead = machine.open > 0
            self._end(machine)

        look()

    def _end(self, machine: Machine) -> None:
        machine.state = "gone"
        self.served.paid += self.world.now - max(machine.launched, 0.0)
        self.left(machine)

    def lose(self, chosen: list[Machine], back: Callable[[int], None] | None = None) -> None:
        """Take the power from instances; the balancer and the group notice later."""
        for machine in chosen:
            machine.dead = True

        def noticed() -> None:
            for machine in chosen:
                if machine in self.known:
                    self.known.remove(machine)
                if machine.state != "gone":
                    self._end(machine)
            self._note()
            if back is not None:
                back(len(chosen))

        self._note()
        way = self.balancer
        after = way.next_check(self.world, way.fails_after) + way.fails_after * way.timeout
        self.world.at(self.world.now + after, noticed)

    def finish(self) -> Served:
        """End the run and add up what is still there."""
        for machine in self.machines:
            if machine.state not in ("gone", "pending"):
                self._end(machine)
        return self.served

    # Requests

    def request(self, counted: Counted, kind: int = 0) -> Program:
        """One request from its arrival to its answer."""
        world, born = self.world, self.world.now
        counted.offered += 1
        self.requests += 1
        self.served.came_at.append(born)
        chosen = self.balancer.pick(world, self.known, self.zones)
        if chosen is not None and not chosen.dead:
            # RequestCountPerTarget is "the average number of requests received by each target", and
            # a target that answers it is too busy has received the request
            # (docs.aws.amazon.com/elasticloadbalancing, CloudWatch metrics of a balancer).
            chosen.taken += 1
        if chosen is None or chosen.dead or len(chosen.cpu.jobs) >= self.waiting + max(
            1, round(self.cores)
        ):  # fmt: skip
            self._fails(counted, born)
            return
        chosen.open += 1
        chosen.held += self.memory
        if self.in_order:
            line = self.lines.setdefault(id(chosen), Places(world, 1))
            yield line.ask()
            if self.quota is None:
                yield world.sleep(world.draw(self.work, self.spread))
            else:  # alone on its CPU, until the CPU time of the period is used up
                yield chosen.cpu.work(world.draw(self.work, self.spread))
            line.leave()
        else:
            yield chosen.cpu.work(world.draw(self.work, self.spread))
        if self.wait:
            yield world.sleep(world.draw(self.wait, 0.5))
        chosen.open -= 1
        chosen.held -= self.memory
        if chosen.dead:
            self._fails(counted, born)
        else:
            counted.answered(born, world.now, kind)

    def _fails(self, counted: Counted, born: float) -> None:
        counted.failed += 1
        self.served.failed_at.append(born)

    def message(self, counted: Counted) -> Program:
        """One message that waits in a queue for a free worker."""
        world, born = self.world, self.world.now
        assert self.queue is not None
        counted.offered += 1
        self.served.came_at.append(born)
        yield self.queue.ask()
        yield world.sleep(world.draw(self.work, self.spread))
        self.queue.leave()
        counted.answered(born, world.now)
