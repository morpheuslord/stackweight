# Roadmap

What comes after 1.0.2. What is ticked is in 1.1.0, whose test release is 1.1.0.dev1. The order can change, and help with any of it is welcome:
[Contributing](https://morpheuslord.github.io/stackweight/project/contributing/) says how to start.

- [ ] **Tests on real systems, with the community.** People run Stackweight on their own stacks and compare it
      with a real monthly bill and with real load. The
      [guide](https://morpheuslord.github.io/stackweight/benchmarks/take-part/) and the issue form are there, and ask for no
      secrets, account numbers or private code. What is still missing are the results, which go on the
      [benchmarks page](https://morpheuslord.github.io/stackweight/benchmarks/).
- [ ] **Real-world operational tests and benchmarks.** Use the whole app the way a team would, day after day:
      install, upgrade, sign in, upload, scan, compare, alerts, backup and restore. Look at how clear and quick each
      screen is, find bugs that the tests missed, and publish how fast the app is and how it holds up with many
      projects, scans and people.
- [x] **Benchmarks for Google Cloud.** Its costs are tested against a separate bill made from the public price list, as
      those of AWS and Azure are.
- [ ] **The last resource types without a price.** Nearly every type of AWS, Azure and Google Cloud has a price, is free,
      or says what to add. [What is missing](https://morpheuslord.github.io/stackweight/benchmarks/missing/) lists the
      rest: new services, prices that no public list holds, and price names that nobody could check yet. The
      [catalog guide](https://morpheuslord.github.io/stackweight/catalog/CONTRIBUTING-CATALOG/) explains how to
      add one without writing Python.
- [x] **Homebrew and macOS.** Every release from 1.1.0 on has a macOS executable for Apple silicon and one for Intel,
      signed like the others, and a Homebrew tap: `brew install morpheuslord/stackweight-tap/stackweight`.
- [x] **A ready-made GitHub Action and GitLab template.** A check of a pull request or merge request takes a few
      lines, as [the guide](https://morpheuslord.github.io/stackweight/getting-started/pull-requests/) shows.
- [x] **Policies.** Rules on the tags that resources must have, checked in a build next to the limits on cost and
      users that `--fail-if` has.
- [ ] **A security map of the running cloud, with cloudg.** An optional step after deployment:
      [cloudg](https://github.com/morpheuslord/cloudg), an open-source tool that maps AWS, Azure and Google Cloud
      accounts and gathers security findings, reads the account. Stackweight lays what it found over the map from
      your code, so that one map shows the attack surface next to cost and load: what is open to the internet, who
      can reach what, and the paths an attacker could take. It also shows where the running cloud differs from the
      code, such as a port that somebody opened by hand. Everything else keeps working from the code alone, without
      access to an account. 1.1.0 has an early version, off by default: in the terminal with
      [`stackweight security`](https://morpheuslord.github.io/stackweight/getting-started/security-map/), in the web
      app, and with scans in the background. Still to come: a trial on real accounts, what an open door costs and
      carries, ways between resources on Azure and Google Cloud, and their logs.
