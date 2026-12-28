# Roadmap

What comes after 1.0.2. The order can change, and help with any of it is welcome:
[Contributing](https://morpheuslord.github.io/stackweight/project/contributing/) says how to start.

- [ ] **Tests on real systems, with the community.** People run Stackweight on their own stacks and compare it
      with a real monthly bill and with real load. This needs a guide on how to take part, and an issue form for
      the results that asks for no secrets, account numbers or private code. The results go on the
      [benchmarks page](https://morpheuslord.github.io/stackweight/benchmarks/).
- [ ] **Real-world operational tests and benchmarks.** Use the whole app the way a team would, day after day:
      install, upgrade, sign in, upload, scan, compare, alerts, backup and restore. Look at how clear and quick each
      screen is, find bugs that the tests missed, and publish how fast the app is and how it holds up with many
      projects, scans and people.
- [ ] **Benchmarks for Google Cloud.** Test its costs against the published price list, as was done for AWS and
      Azure. So far only the examples on its own price pages were checked.
- [ ] **More resource types with a price.** Work through the types that an estimate shows without a cost model,
      the most used first, on AWS, Azure and Google Cloud. The
      [catalog guide](https://morpheuslord.github.io/stackweight/catalog/CONTRIBUTING-CATALOG/) explains how to
      add one without writing Python.
- [ ] **Homebrew and macOS.** A macOS executable in every release, signed like the others, and a Homebrew tap.
      Today `pip` is the way on a Mac.
- [ ] **A ready-made GitHub Action and GitLab template.** A check of a pull request or merge request should take a
      few lines, with a short quick start. Today you copy the files from
      [the guide](https://morpheuslord.github.io/stackweight/getting-started/pull-requests/).
- [ ] **Policies.** Rules on the tags that resources must have, checked in a build next to the limits on cost and
      users that `--fail-if` has.
