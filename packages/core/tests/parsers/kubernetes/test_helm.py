"""Charts: the template language, values and subcharts, and what stops a hostile chart."""

from __future__ import annotations

import io
import tarfile
import time
from pathlib import Path
from typing import Any

import pytest

from stackweight.ingest.inventory import walk_files
from stackweight.ingest.tree import Tree
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.helm import ChartValues, render_chart
from stackweight.parsers.kubernetes.helm.errors import TemplateError
from stackweight.parsers.kubernetes.helm.evaluate import Engine
from stackweight.parsers.kubernetes.helm.semver import meets
from stackweight.parsers.kubernetes.helm.values import to_yaml
from stackweight.parsers.kubernetes.objects import ObjectSet
from stackweight.parsers.registry import parse_stack

CHART = Path(__file__).parents[2] / "fixtures" / "stacks" / "kubernetes" / "chart"
VALUES: dict[str, Any] = {
    "name": "web",
    "count": 3,
    "ratio": 0.5,
    "on": True,
    "none": None,
    "list": ["b", "a", "c"],
    "map": {"y": 2, "x": 1},
    "deep": {"a": {"b": "c"}},
    "text": "two\nlines\n",
}


def write(text: str, values: object = None) -> str:
    """Render one template with ``values`` as ``.Values``."""
    engine = Engine(lambda message, name, line: None)
    parsed = engine.add("t.yaml", text, "t.yaml")
    return engine.render("t.yaml", parsed, {"Values": VALUES if values is None else values})


# Expected texts are what `helm template` or the functions' own documentation give.
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{{ .Values.name }}-{{ .Values.count }}", "web-3"),
        ("a  {{- 1 -}}  b", "a1b"),
        ("a {{/* no */}} b", "a  b"),
        ("a {{- /* no */ -}} b", "ab"),
        ("{{ .Values.none }}|{{ .Values.missing }}", "|"),
        ("{{ .Values.missing | default `x` }}", "x"),
        ("{{ if and .Values.on (gt .Values.count 2) }}y{{ else }}n{{ end }}", "y"),
        ("{{ if not .Values.on }}1{{ else if eq .Values.name `web` `api` }}2{{ end }}", "2"),
        ("{{ with .Values.deep.a }}{{ .b }}{{ $.Values.name }}{{ end }}", "cweb"),
        ("{{ with .Values.missing }}1{{ else with .Values.name }}{{ . }}{{ end }}", "web"),
        ("{{ range $i, $v := .Values.list }}{{ $i }}{{ $v }} {{ end }}", "0b 1a 2c "),
        ("{{ range $k, $v := .Values.map }}{{ $k }}={{ $v }};{{ end }}", "x=1;y=2;"),
        ("{{ range .Values.missing }}1{{ else }}none{{ end }}", "none"),
        ("{{ range until 5 }}{{ if eq . 1 }}{{ continue }}{{ end }}"
         "{{ if eq . 3 }}{{ break }}{{ end }}{{ . }}{{ end }}", "02"),
        ("{{ $x := 1 }}{{ if true }}{{ $x = 2 }}{{ $y := 3 }}{{ end }}{{ $x }}", "2"),
        ("{{ define `n` }}[{{ .a }}]{{ end }}{{ template `n` (dict `a` 1) }}", "[1]"),
        ("{{ define `n` }}x\ny{{ end }}k:{{ include `n` . | nindent 2 }}", "k:\n  x\n  y"),
        ("{{ define `n` }}{{ .Values.missing }}{{ end }}{{ if include `n` . }}[{{ include `n` . }}]"
         "{{ end }}{{ tpl `{{ .Values.none }}` . | len }}", "[]0"),
        ("{{ block `n` .Values }}{{ .name }}{{ end }}", "web"),
        ("{{ tpl `{{ .Values.name }}!` . }}", "web!"),
        ("{{ if ne (toString .Values.missing) `<nil>` }}set{{ else }}not set{{ end }}", "not set"),
        ("{{ print 1 2 `a` true nil }} {{ toStrings (list 1 nil) }}{{ sortAlpha (list `b` nil) }}",
         "1 2atrue <nil> [1][b]"),
        ("{{ .Values.list }} {{ .Values.map }}", "[b a c] map[x:1 y:2]"),
        ("{{ printf `%05.1f|%-4s|%4d|%q|%v|%t|%%|%x` 2.25 `a` 7 `q` .Values.list true 255 }}",
         "002.2|a   |   7|\"q\"|[b a c]|true|%|ff"),
        ("{{ printf `%[2]s-%[1]s` `a` `b` }} {{ printf `%T|% d|%#x|%q` `c` 5 255 (list `a`) }}",
         'b-a string| 5|0xff|["a"]'),
        ("{{ title `foo-bar a_b` }} {{ round -1.5 0 }} {{ round 2.5 0 }}", "Foo-Bar A_b -2 3"),
        ("{{ toJson (dict `a` `<b>`) }}{{ html `<a>` }}{{ urlquery `a b&` }}",
         '{"a":"\\u003cb\\u003e"}&lt;a&gt;a+b%26'),
        ("{{ base `/` }} {{ ext `.env` }} {{ dir `//a/b/` }} {{ base `` }} {{ dir `a` }}",
         "/ .env /a/b . ."),
        ("{{ ternary `a` `b` .Values.on }}{{ coalesce `` nil `c` }}", "ac"),
        ("{{ index .Values.list 1 }}{{ index .Values.deep `a` `b` }}", "ac"),
        ("{{ dig `a` `z` `none` .Values.deep }}", "none"),
        ("{{ list 3 1 2 | join `,` }}{{ sortAlpha .Values.list | first }}", "3,1,2a"),
        ("{{ add 1 2 3 }}{{ sub 5 7 }}{{ div 7 2 }}{{ mod 7 4 }}{{ mul 2 3 }}", "6-2336"),
        ("{{ 1.0 }} {{ 1e3 }} {{ 0x10 }} {{ .Values.ratio }}", "1 1000 16 0.5"),
        ("{{ range list `42` `42.0` `-7` `010` `0x1F` `1_000` `4.7` `1e3` ` 5` `08` `5m` nil }}"
         "{{ int . }} {{ end }}", "42 42 -7 8 31 1000 0 0 0 0 0 0 "),
        ("{{ atoi `010` }} {{ atoi `4.0` }} {{ add `2` 3.9 true }}", "10 0 6"),
        ("{{ int (mulf 0.29 100) }} {{ floor (divf 0.3 0.1) }} {{ addf 0.1 0.2 }}", "29 3 0.3"),
        ("{{ subf 5 1 2.5 }} {{ divf 1 3 }} {{ mulf 1.1 1.1 2 }}", "1.5 0.3333333333333333 2.42"),
        ("{{ trunc 3 `abcdef` }}{{ trunc -2 `abcdef` }}{{ trimSuffix `-` `x-` }}", "abcefx"),
        ("{{ `Some Name` | kebabcase }} {{ `a-b_c` | camelcase }}", "some-name ABC"),
        ("{{ regexReplaceAll `a(x*)b` `-ab-axxb-` `${1}W` }}", "-W-xxW-"),
        ("{{ regexReplaceAll `(?P<n>a)|b` `ab` `<$n$2$1W$$\\1>` }}", "<a$\\1><$\\1>"),
        ("{{ regexMatch `^[a-z]+$` `web` }}{{ regexFind `[0-9]+` `ab12` }}", "true12"),
        ("{{ hasKey .Values.map `x` }}{{ has `a` .Values.list }}", "truetrue"),
        ("{{ $m := merge (dict `a` 1) (dict `a` 2 `b` 3) }}{{ $m.a }}{{ $m.b }}", "13"),
        ("{{ $m := mergeOverwrite (dict `a` 1) (dict `a` 2) }}{{ $m.a }}", "2"),
        ("{{ mergeOverwrite (dict `on` true `n` 3 `t` `x`) (dict `on` false `n` 0 `t` ``) }}",
         "map[n:0 on:false t:]"),
        ("{{ mergeOverwrite (dict `a` (dict `b` 1 `c` 2)) (dict `a` (dict `b` 0) `l` list) }}",
         "map[a:map[b:0 c:2] l:[]]"),
        ("{{ mergeOverwrite (dict `a` (dict `b` 1)) (dict `a` dict) (dict `c` nil) }}",
         "map[a:map[b:1] c:<nil>]"),
        ("{{ merge (dict `a` 0 `b` false) (dict `a` 1 `b` nil `c` nil) }}", "map[a:1 b:false]"),
        ("{{ kindIs `map` .Values.map }}{{ kindOf .Values.name }}", "truestring"),
        ("{{ `aGk=` | b64dec }}{{ `hi` | b64enc }}", "hiaGk="),
        ("{{ `a` | sha256sum | trunc 8 }}", "ca978112"),
        ("{{ semverCompare `>=1.19-0` `1.35.0` }}", "true"),
        ("{{ (.Values.missing).deeper }}ok", "ok"),
        ("{{ mustToJson .Values.map }}{{ `[1]` | fromJsonArray | first }}", '{"x":1,"y":2}1'),
        ("{{ (`a: {b: 1}` | fromYaml).a.b }}", "1"),
        ("{{ print 1 `a` }}{{ quote `a\"b` }}{{ squote `a` }}", "1a\"a\\\"b\"'a'"),
    ],
)  # fmt: skip
def test_template_language(text: str, expected: str) -> None:
    assert write(text) == expected


@pytest.mark.parametrize(
    "value",
    [
        {"a": [1, 2.5, "3", True, None, "true", "", " x ", "a: b", "# c", "- d"]},
        {"text": "one\ntwo\n", "strip": "one\ntwo", "keep": "a\n\n", "odd": "  x\ny"},
        {"nested": [{"a": [{"b": 1}, [1, [2]]]}, {}, []], "k: y": {"on": "off"}},
        {"tpl": '{{ include "x" . }}', "win": "a\\b\t", "bell": "\x07", "date": "2024-01-01"},
        [],
        "plain",
    ],
)
def test_yaml_is_read_back_as_it_was(value: object) -> None:
    (document,) = read_documents(to_yaml(value) + "\n")
    assert document.data == value


@pytest.mark.parametrize(
    ("wanted", "version", "met"),
    [
        ("^1.2.3", "1.9.0", True),
        ("^1.2.3", "2.0.0", False),
        ("^0.2.3", "0.3.0", False),
        ("~1.2", "1.2.9", True),
        ("~1.2", "1.3.0", False),
        ("1.x || >=3", "3.1.0", True),
        ("1.2 - 1.4", "1.3.7", True),
        (">=1.21, <1.30", "1.35.0", False),
        (">= 1.21", "1.35.0", True),
        (">=1.21", "1.35.0-eks-1", False),
        (">=1.21-0", "1.35.0-eks-1", True),
        ("!=1.2.3", "1.2.3", False),
        ("*", "9.9.9", True),
    ],
)
def test_version_ranges(wanted: str, version: str, met: bool) -> None:
    assert meets(wanted, version) is met


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("a\n{{ if }}", "missing"),
        ("a\n{{ if true }}", "no end"),
        ("{{ end }}", "closes nothing"),
        ("a\n\n{{ nope 1 }}", "nope is not known"),
        ("{{ fail `stop here` }}", "stop here"),
        ("{{ template `none` . }}", "no template named"),
        ("{{ .Values.name", "end of the file"),
        ("{{ div 1 0 }}", "divided by zero"),
        ("{{ `x` | int | repeat }}", "arguments"),
    ],
)
def test_what_is_wrong_is_named_with_its_line(text: str, said: str) -> None:
    with pytest.raises(TemplateError) as caught:
        write(text)
    assert said in caught.value.message
    line = text.rstrip("\n").count("\n") + 1
    assert (caught.value.name, caught.value.line) == ("t.yaml", line)


@pytest.mark.no_cover
@pytest.mark.parametrize(
    "text",
    [
        "{{ range until 100000 }}{{ range until 100000 }}{{ end }}{{ end }}",
        "{{ range 999999999999 }}{{ end }}",
        "{{ until 999999999 }}",
        "{{ repeat 999999999 `x` }}",
        "{{ define `a` }}{{ include `a` . }}{{ end }}{{ include `a` . }}",
        "{{ $x := `xxxxxxxx` }}{{ range until 60 }}{{ $x = cat $x $x }}{{ end }}",
        "{{ $x := list 1 }}{{ range until 60 }}{{ $x = list $x $x }}{{ end }}{{ toYaml $x }}",
        "{{ $x := dict }}{{ $_ := set $x `a` $x }}{{ toYaml $x }}",
        "{{ $x := dict }}{{ $_ := set $x `a` $x }}{{ eq $x (deepCopy $x) }}",
        "{{ regexMatch `(a+)+$` (print (repeat 60 `a`) `!`) }}",
        "{{ range until 5000 }}{{ regexMatch `(a|a)*$` (print (repeat 22 `a`) `!`) }}{{ end }}",
        "{{ printf `%999999999d` 1 }}",
        "{{ $x := 9 }}{{ range until 99 }}{{ $x = mul $x $x }}{{ end }}",
        "{{ tpl `{{ tpl . . }}` `{{ tpl . . }}` }}",
        "{{ " + "(" * 5000 + "1" + ")" * 5000 + " }}",
        "{{ if true }}" * 5000 + "{{ end }}" * 5000,
        "{{ index (list 1) 5 }}",
        "{{ slice `abc` -1 }}",
    ],
)
def test_hostile_templates_stop(text: str) -> None:
    start = time.process_time()
    with pytest.raises(TemplateError):
        write(text)
    assert time.process_time() - start < 20


def render(root: Path, given: ChartValues | None = None, chart: str = ".") -> ObjectSet:
    tree = Tree(root)
    for _, found in walk_files(root):
        tree.add(found)
    return render_chart(tree, Path(chart), given)


def files(root: Path, texts: dict[str, str]) -> Path:
    for rel, text in texts.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


def test_the_store_chart() -> None:
    found = render(CHART)
    assert [w for w in found.warnings if w.code != "helm_values"] == []
    by_key = {(o.kind, o.name): o.data for o in found.objects}
    assert len(by_key) == 24
    assert ("Ingress", "store") not in by_key
    assert not any(o.kind == "Pod" for o in found.objects)  # helm test's own pod
    front = by_key["Deployment", "store-frontend"]
    assert "replicas" not in front["spec"]  # its autoscaler decides
    (container,) = front["spec"]["template"]["spec"]["containers"]
    assert container["image"] == "registry.example.com/store/frontend:7.3.1"
    assert container["resources"]["limits"] == {"cpu": "500m", "memory": "512Mi"}
    cart = by_key["Deployment", "store-cart"]["spec"]["template"]["spec"]["containers"][0]
    assert cart["env"] == [{"name": "REDIS_ADDR", "value": "store-cache:6379"}]
    cache = by_key["StatefulSet", "store-cache"]["spec"]
    claim = cache["volumeClaimTemplates"][0]["spec"]
    assert claim["resources"]["requests"]["storage"] == "32Gi"  # the parent's value wins


def test_values_files_and_settings_go_over_the_charts_own() -> None:
    given = ChartValues(
        files=[CHART / "values-prod.yaml"],
        settings={
            "services.mail.replicas": 4,
            "tolerations[0].key": "spot",
            r"ingress.annotations.example\.com/team": "store",
            "cache.enabled": False,
        },
    )
    found = {(o.kind, o.name): o.data for o in render(CHART, given).objects}
    assert found["HorizontalPodAutoscaler", "store-frontend"]["spec"]["maxReplicas"] == 60
    assert found["Deployment", "store-mail"]["spec"]["replicas"] == 4
    assert found["Deployment", "store-mail"]["spec"]["template"]["spec"]["tolerations"] == [
        {"key": "spot"}
    ]
    ingress = found["Ingress", "store"]
    assert ingress["metadata"]["annotations"]["example.com/team"] == "store"
    assert ("StatefulSet", "store-cache") not in found


def test_unused_values_files_are_named() -> None:
    (note,) = [w for w in render(CHART).warnings if w.code == "helm_values"]
    assert "values-prod.yaml" in note.message
    assert "--var-file" in note.message


ONE = "apiVersion: v2\nname: app\nversion: 1.0.0\n"
POD = "apiVersion: v1\nkind: Pod\nmetadata: {name: %s}\nspec: {containers: [{name: a}]}\n"


def test_dependency_that_is_not_here_stays_unknown(tmp_path: Path) -> None:
    deps = (
        "dependencies:\n- {name: redis, version: 19.x, repository: 'https://charts.example.com'}\n"
    )
    files(tmp_path, {"Chart.yaml": ONE + deps, "templates/pod.yaml": POD % "web"})
    stack = parse_stack(tmp_path, ParseOptions())
    chart = stack.resource("kubernetes.helm_chart.default/redis")
    assert chart.attributes["repository"].value == "https://charts.example.com"
    (warning,) = [w for w in stack.warnings if w.code == "helm_dependency"]
    assert "helm dependency update" in warning.message
    assert warning.origin is not None and warning.origin.file == "Chart.yaml"


def test_conditions_tags_aliases_and_globals(tmp_path: Path) -> None:
    sub = "apiVersion: v2\nname: sub\nversion: 1.0.0\n"
    pod = POD % "{{ .Chart.Name }}-{{ .Values.color }}-{{ .Values.global.env }}"
    texts = {
        "Chart.yaml": ONE
        + "dependencies:\n"
        + "- {name: sub, version: 1.0.0, condition: sub.enabled}\n"
        + "- {name: sub, version: 1.0.0, alias: second, tags: [extra]}\n"
        + "- {name: sub, version: 1.0.0, alias: third, tags: [none]}\n",
        "values.yaml": (
            "global: {env: prod}\nsub: {enabled: false}\nsecond: {color: blue}\n"
            "tags: {extra: true, none: false}\n"
        ),
        "charts/sub/Chart.yaml": sub,
        "charts/sub/values.yaml": "color: red\n",
        "charts/sub/templates/p.yaml": pod,
    }
    found = render(files(tmp_path, texts))
    assert [o.name for o in found.objects] == ["second-blue-prod"]


def test_conditions_and_imports_see_the_defaults_of_a_subchart(tmp_path: Path) -> None:
    """A part that its own values switch off stays off, and its tags are the whole chart's."""
    inner = "apiVersion: v2\nname: deep\nversion: 1.0.0\n"
    texts = {
        "Chart.yaml": ONE
        + "dependencies:\n"
        + "- {name: dark, version: 1.0.0, condition: dark.enabled}\n"
        + "- {name: lit, version: 1.0.0, condition: 'no,lit.enabled', import-values: [size]}\n",
        "values.yaml": "tags: {extra: false}\nlit: {exports: {size: {cpu: 2}}}\n",
        "templates/p.yaml": POD % "{{ .Values.cpu }}-{{ .Values.memory }}",
        "charts/dark/Chart.yaml": inner.replace("deep", "dark"),
        "charts/dark/values.yaml": "enabled: false\n",
        "charts/dark/templates/p.yaml": POD % "dark",
        "charts/lit/Chart.yaml": inner.replace("deep", "lit")
        + "dependencies: [{name: deep, version: 1.0.0, tags: [extra]}]\n",
        "charts/lit/values.yaml": "enabled: true\nexports: {size: {cpu: 1, memory: 4}}\n",
        "charts/lit/templates/p.yaml": POD % "lit",
        "charts/lit/charts/deep/Chart.yaml": inner,
        "charts/lit/charts/deep/templates/p.yaml": POD % "deep",
    }
    found = render(files(tmp_path, texts))
    assert sorted(o.name for o in found.objects) == ["2-4", "lit"]


def test_ignored_files_and_objects_beside_the_tests(tmp_path: Path) -> None:
    hook = "{name: ping, annotations: {helm.sh/hook: test}}"
    texts = {
        "Chart.yaml": ONE,
        ".helmignore": "# drafts\n*.bak\ndraft-?.yaml\nold/\n/templates/no.yaml\n",
        "templates/a.yaml": POD % "a",
        "templates/draft-1.yaml": POD % "draft",
        "templates/old/b.yaml": POD % "old",
        "templates/no.yaml": POD % "no",
        "templates/sub/no.yaml": POD % "sub",
        "templates/tests/fixture.yaml": POD % "fixture",
        "templates/tests/ping.yaml": (POD % "ping").replace("{name: ping}", hook),
    }
    found = render(files(tmp_path, texts))
    assert sorted(o.name for o in found.objects) == ["a", "fixture", "sub"]


def test_null_takes_a_default_away(tmp_path: Path) -> None:
    """In any values file or setting, for the chart and for the charts below it."""
    show = POD % "x{{ range $k, $v := .Values }}{{ if ne $k `global` }}-{{ $k }}{{ end }}{{ end }}"
    texts = {
        "Chart.yaml": ONE,
        "values.yaml": "a: 1\nb: 1\nc: 1\nkeep: 1\nsub: {b: 2}\n",
        "first.yaml": "a: null\nb: 5\n",
        "second.yaml": "b: null\nsub: {a: null, b: null}\n",
        "templates/p.yaml": show,
        "charts/sub/Chart.yaml": "apiVersion: v2\nname: sub\nversion: 1.0.0\n",
        "charts/sub/values.yaml": "a: 1\nb: 1\nkeep: 1\n",
        "charts/sub/templates/p.yaml": show,
    }
    root = files(tmp_path, texts)
    given = ChartValues(files=[root / "first.yaml", root / "second.yaml"], settings={"c": None})
    assert sorted(o.name for o in render(root, given).objects) == ["x-keep", "x-keep-sub"]


def test_packed_dependency(tmp_path: Path) -> None:
    files(tmp_path, {"Chart.yaml": ONE, "charts/.keep": ""})
    with tarfile.open(tmp_path / "charts" / "sub-1.0.0.tgz", "w:gz") as archive:
        for name, text in {
            "sub/Chart.yaml": "apiVersion: v2\nname: sub\nversion: 1.0.0\n",
            "sub/values.yaml": "name: packed\n",
            "sub/templates/p.yaml": POD % "{{ .Values.name }}",
            "../outside.yaml": "x",
        }.items():
            info = tarfile.TarInfo(name)
            info.size = len(text)
            archive.addfile(info, io.BytesIO(text.encode()))
    found = render(tmp_path)
    assert [o.name for o in found.objects] == ["packed"]
    assert found.objects[0].origin.file == "charts/sub-1.0.0.tgz"


def test_one_broken_template_costs_only_itself(tmp_path: Path) -> None:
    texts = {
        "Chart.yaml": ONE,
        "templates/a.yaml": POD % "a",
        "templates/b.yaml": "x: 1\n{{ .Values.x | nope }}\n",
        "templates/c.yaml": "x: 1\n\n{{ if }}\n",
        "templates/d.yaml": POD % "{{ required `a name is needed` .Values.name }}",
        "templates/e.yaml": "a: [\n",
    }
    found = render(files(tmp_path, texts))
    assert sorted(o.name for o in found.objects) == ["a", "unset"]
    places = {
        (w.origin.file, w.origin.line): w.message for w in found.warnings if w.origin is not None
    }
    assert "nope" in places["templates/b.yaml", 2]
    assert "missing" in places["templates/c.yaml", 3]
    assert "a name is needed" in places["templates/d.yaml", 3]
    assert ("templates/e.yaml", None) in places


def test_files_and_release(tmp_path: Path) -> None:
    texts = {
        "Chart.yaml": ONE,
        "conf/a.ini": "k=1\n",
        "conf/b.ini": "k=2\n",
        "templates/m.yaml": (
            "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: '{{ .Release.Name }}'}\n"
            "data:\n{{ (.Files.Glob `conf/*.ini`).AsConfig | indent 2 }}\n"
            "  one: {{ .Files.Get `conf/a.ini` | trim }}\n"
            "  names: '{{ range $p, $_ := .Files.Glob `conf/*` }}{{ base $p }} {{ end }}'\n"
        ),
    }
    given = ChartValues(release="shop", namespace="eu")
    (item,) = render(files(tmp_path, texts), given).objects
    assert (item.name, item.namespace) == ("shop", "eu")
    assert item.data["data"] == {
        "a.ini": "k=1\n",
        "b.ini": "k=2\n",
        "one": "k=1",
        "names": "a.ini b.ini ",
    }


def test_kustomize_renders_a_chart_beside_it(tmp_path: Path) -> None:
    texts = {
        "kustomization.yaml": (
            "namePrefix: eu-\nhelmCharts:\n"
            "- {name: app, releaseName: r, namespace: n, valuesInline: {name: web}}\n"
            "- {name: far, repo: 'https://charts.example.com', version: 1.0.0}\n"
        ),
        "charts/app/Chart.yaml": ONE,
        "charts/app/templates/p.yaml": POD % "{{ .Release.Name }}-{{ .Values.name }}",
    }
    stack = parse_stack(files(tmp_path, texts), ParseOptions())
    pods = [r.address for r in stack.resources if r.type == "kubernetes_pod"]
    assert pods == ["kubernetes.kubernetes_pod.n/eu-r-web"]
    assert any("far from https://charts.example.com" in w.message for w in stack.warnings)


def test_options_reach_the_chart() -> None:
    options = ParseOptions(
        var_files=[CHART / "values-prod.yaml"], var_overrides={"defaults.replicas": 5}
    )
    stack = parse_stack(CHART, options)
    ads = stack.resource("kubernetes.kubernetes_deployment.default/store-ads")
    assert ads.attributes["replicas"].value == 5
    assert ads.source_ref is not None and ads.source_ref.file == "templates/services.yaml"


BROKEN_VALUES = "replicas: 9\n<<<<<<< HEAD\nimage: x\n"
SMALL_CHART = {
    "Chart.yaml": "apiVersion: v2\nname: web\nversion: 1.0.0\n",
    "values.yaml": "replicas: 2\n",
    "templates/web.yaml": (
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\n"
        "spec: {replicas: {{ .Values.replicas }}}\n"
    ),
}


@pytest.mark.parametrize("broken", ["values.yaml", "prod.yaml"])
def test_values_that_cannot_be_read_are_told(tmp_path: Path, broken: str) -> None:
    files(tmp_path, {**SMALL_CHART, broken: BROKEN_VALUES})
    given = [Path("prod.yaml")] if broken == "prod.yaml" else []
    stack = parse_stack(tmp_path, ParseOptions(var_files=given))
    (warning,) = [w for w in stack.warnings if w.code == "helm_left_out"]
    assert f"the values in {broken} were not read" in warning.message
    assert warning.origin is not None
    assert warning.origin.file == broken


@pytest.mark.parametrize("about", ["", "apiVersion v2\nname: web\n"])
def test_a_chart_whose_description_is_broken_is_told(tmp_path: Path, about: str) -> None:
    files(tmp_path, {**SMALL_CHART, "Chart.yaml": about})
    stack = parse_stack(tmp_path, ParseOptions())
    (warning,) = stack.warnings
    assert (warning.code, warning.message) == ("helm_left_out", "Chart.yaml cannot be read")
