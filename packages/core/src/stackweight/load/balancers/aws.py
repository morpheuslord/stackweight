"""Elastic Load Balancing: listeners, their rules, and what is registered in a target group.

What the balancer does is from the ALB guide, read on 2026-12-26: rules are looked at in the order
of their priority and the default one last; the weights of target groups are 0 to 999; "the load
balancer does not automatically fail over to a target group with healthy targets"
(https://docs.aws.amazon.com/elasticloadbalancing/latest/application/rule-action-types.html).
Every healthy target of a group gets as much as any other, whoever started it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Final

from stackweight.load.balancers.model import Balancer, Listener, Match, Pattern, Rule, Send
from stackweight.load.balancers.naming import Names, blocks, first, number, plain, strings
from stackweight.load.balancers.sorting import alike

__all__ = ["Registered", "load_balancers", "registered"]

_GROUP: Final = "aws_lb_target_group"
_KINDS: Final = {
    "application": "Application Load Balancer",
    "network": "Network Load Balancer",
    "gateway": "Gateway Load Balancer",
}
type Registered = Mapping[str, Sequence[str]]
"""What is registered in each target group."""


def registered(names: Names) -> dict[str, list[str]]:
    """Return the servers, scaling groups, services and functions of each target group."""
    out: dict[str, list[str]] = {}

    def add(groups: Sequence[str], members: Sequence[str]) -> None:
        for group in groups:
            here = out.setdefault(group, [])
            here += [m for m in members if m not in here]

    for address in names.of_type("aws_lb_target_group_attachment"):
        groups = _groups(names, address, "target_group_arn")
        add(groups, _targets(names, address))
    for address in names.of_type("aws_autoscaling_group"):
        add(_groups(names, address, "target_group_arns"), [address])
        for source in names.blocks(address, "traffic_source"):
            add(names.named(source.get("identifier"), _GROUP), [address])
    for address in names.of_type("aws_autoscaling_attachment"):
        group = names.one(address, "autoscaling_group_name", "aws_autoscaling_group")
        for name in ("lb_target_group_arn", "alb_target_group_arn"):
            add(_groups(names, address, name), [group] if group else [])
    for address in names.of_type("aws_autoscaling_traffic_source_attachment"):
        group = names.one(address, "autoscaling_group_name", "aws_autoscaling_group")
        for source in names.blocks(address, "traffic_source"):
            add(names.named(source.get("identifier"), _GROUP), [group] if group else [])
    for address in names.of_type("aws_ecs_service"):
        listed = names.blocks(address, "load_balancer")
        found = [g for b in listed for g in names.named(b.get("target_group_arn"), _GROUP)]
        add(found or names.used(address, _GROUP, attribute="load_balancer"), [address])
    return out


def _groups(names: Names, address: str, name: str) -> list[str]:
    return names.named(names.get(address, name), _GROUP) or names.used(
        address, _GROUP, attribute=name
    )


def _targets(names: Names, address: str) -> list[str]:
    found = names.in_text(names.get(address, "target_id")) or names.used(
        address, attribute="target_id"
    )
    # An alias of a function, and an address of a server's card, stand for what they belong to.
    aliases = [f for a in found for f in names.used(a, "aws_lambda_function")]
    cards = [i for a in found if names.type_of(a) == "aws_network_interface"
             for i in names.users(a, "aws_instance")]  # fmt: skip
    return cards or [f for f in aliases if names.type_of(found[0]) == "aws_lambda_alias"] or found


def sends(names: Names, group: str, members: Registered, weight: float = 1.0) -> list[Send]:
    """Return where a target group sends requests: one place for each kind of member."""
    found = alike(names, members.get(group, ()))
    if not found:
        return [Send((), weight, through=group)]
    several = len(found) > 1
    return [
        Send(
            to=to,
            weight=weight,
            through=group,
            counted=several,
            key=f"{group} {to[0]}" if several else group,
        )
        for to in found
    ]


def load_balancers(names: Names, members: Registered) -> list[Balancer]:
    """Return the application, network and classic load balancers of a stack."""
    out: list[Balancer] = []
    rules = names.by_owner(("aws_lb_listener_rule",), "listener_arn", "aws_lb_listener")
    listeners = names.by_owner(("aws_lb_listener",), "load_balancer_arn", "aws_lb")
    for address in names.of_type("aws_lb"):
        kind = _KINDS.get(names.text(address, "load_balancer_type"), _KINDS["application"])
        out.append(
            Balancer(
                address,
                kind,
                tuple(
                    _listener(names, listener, rules.get(listener, []), members)
                    for listener in listeners.get(address, [])
                ),
                internal=names.get(address, "internal") is True,
            )
        )
    out += [_classic(names, address) for address in names.of_type("aws_elb")]
    return out


def _listener(names: Names, address: str, rules: Sequence[str], members: Registered) -> Listener:
    ordered = sorted(rules, key=lambda r: (number(names.get(r, "priority"), 1e6), r))
    made = [
        _rule(names, r, "action", members, _matches(names.blocks(r, "condition")), _label(names, r))
        for r in ordered
    ]
    for written in sorted(
        map(plain, names.blocks(address, "rule")), key=lambda r: number(r.get("priority"), 1e6)
    ):  # an Ansible listener holds its rules
        label = f"priority {written.get('priority')}"
        found = _matches(blocks(written.get("conditions")))
        made.append(_rule(names, address, "rule", members, found, label, written.get("actions")))
    default = _rule(names, address, "default_action", members, (), "default action")
    return Listener(
        port=int(number(names.get(address, "port"), 0)),
        protocol=names.text(address, "protocol").upper(),
        rules=(*made, default),
        source=address,
    )


def _label(names: Names, address: str) -> str:
    priority = names.get(address, "priority")
    return f"priority {priority}" if isinstance(priority, int | float) else "rule"


def _rule(
    names: Names,
    address: str,
    setting: str,
    members: Registered,
    matches: tuple[Match, ...],
    label: str,
    given: object = None,
) -> Rule:
    for action in map(plain, blocks(given) or names.blocks(address, setting)):
        kind = str(action.get("type") or "forward").replace("_", "-").lower()
        if kind == "redirect":
            return Rule(matches, source=address, label=label, answers="a redirect")
        if kind == "fixed-response":
            code = first(action, "fixed_response").get("status_code")
            text = f"the answer {code}" if code else "an answer of its own"
            return Rule(matches, source=address, label=label, answers=text)
        if kind != "forward":  # a sign-in comes before the forward
            continue
        listed = [
            (g, number(t.get("weight"), 1.0))
            for t in (
                *blocks(action, "forward", "target_group"),
                *blocks(action, "forward_config", "target_groups"),
            )
            for g in _named_group(names, t)
        ]
        single = _named_group(names, action)
        listed = listed or [(g, 1.0) for g in single]
        if not listed:
            linked = names.used(address, _GROUP, attribute=setting)
            if len(linked) != 1:
                why = "the target group it forwards to is not in the code"
                return Rule(matches, source=address, label=label, unread=why)
            listed = [(linked[0], 1.0)]
        found = tuple(s for g, weight in listed for s in sends(names, g, members, weight))
        return Rule(matches, found, address, label)
    why = "it has no action that says where requests go"
    return Rule(matches, source=address, label=label, unread=why)


def _named_group(names: Names, block: Mapping[str, Any]) -> list[str]:
    for key in ("arn", "target_group_arn", "target_group_name"):
        if found := names.named(block.get(key), _GROUP):
            return found
    return []


_FIELDS: Final = {
    "host-header": "host_header",
    "path-pattern": "path_pattern",
    "http-request-method": "http_request_method",
    "http-header": "http_header",
    "query-string": "query_string",
    "source-ip": "source_ip",
}


def _globs(values: object) -> tuple[Pattern, ...]:
    return tuple(Pattern(v, "glob") for v in strings(values))


def _matches(conditions: Sequence[Mapping[str, Any]]) -> tuple[Match, ...]:
    """Return the conditions of one rule, which must all hold."""
    hosts: tuple[Pattern, ...] = ()
    paths: tuple[Pattern, ...] = ()
    methods: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    headers: list[tuple[str, tuple[Pattern, ...]]] = []
    query: list[tuple[str, tuple[Pattern, ...]]] = []
    for condition in conditions:
        # Old rules and CloudFormation say the field and give its values beside it.
        field = _FIELDS.get(str(condition.get("field") or ""), "")
        beside = condition.get("values") or first(condition, "path_pattern").get("values")
        for name in _FIELDS.values():
            if field and name != field:
                continue
            block = first(condition, name) or first(condition, f"{name}_config")
            values = block.get("values") or (beside if field else None)
            regexes = tuple(Pattern(v, "regex") for v in strings(block.get("regex_values")))
            if name == "host_header":
                hosts += tuple(Pattern(v.lower(), "glob") for v in strings(values)) + regexes
            elif name == "path_pattern":
                paths += _globs(values) + regexes
            elif name == "http_request_method":
                methods += tuple(v.upper() for v in strings(values))
            elif name == "source_ip":
                sources += strings(values)
            elif name == "http_header" and block.get("http_header_name"):
                headers.append((str(block["http_header_name"]).lower(), _globs(values) + regexes))
            elif name == "query_string":
                for pair in blocks(condition, "query_string") + blocks(block, "values"):
                    if isinstance(pair.get("value"), str):
                        key = str(pair.get("key") or "*")
                        query.append((key, _globs(pair["value"])))
    return (Match(hosts, paths, methods, tuple(headers), tuple(query), sources),)


def _classic(names: Names, address: str) -> Balancer:
    members = names.named(names.get(address, "instances"), "aws_instance") or names.used(
        address, "aws_instance", attribute="instances"
    )
    for attachment in names.users(address, "aws_elb_attachment"):
        found = names.one(attachment, "instance", "aws_instance")
        members += [found] if found else []
    members += names.users(address, "aws_autoscaling_group", attribute="load_balancers")
    for attachment in names.users(address, "aws_autoscaling_attachment", attribute="elb"):
        group = names.one(attachment, "autoscaling_group_name", "aws_autoscaling_group")
        members += [group] if group else []
    # A group may name the balancer instead of referring to it.
    named = [
        g
        for g in names.of_type("aws_autoscaling_group")
        if address in names.named(names.get(g, "load_balancers"), "aws_elb")
    ]
    places = sends(names, address, {address: list(dict.fromkeys([*members, *named]))})
    rule = Rule(sends=tuple(places), source=address, label="its instances")
    ports = [
        (int(number(b.get("lb_port"), 0)), str(b.get("lb_protocol") or "").upper())
        for b in names.blocks(address, "listener")
    ]
    listeners = tuple(Listener(p, protocol, (rule,), address) for p, protocol in ports or [(0, "")])
    internal = names.get(address, "internal") is True
    return Balancer(address, "Classic Load Balancer", listeners, internal=internal)
