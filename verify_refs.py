#!/usr/bin/env python3
"""Verify every converted reference in the secondlife-skills repo:
frontmatter/YAML validity, markdown fence balance, JSON block validity,
and entry counts cross-checked against the canonical sources in sources/
when those git-ignored source files are present."""
import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None

ROOT = os.path.dirname(os.path.abspath(__file__))
SK = os.path.join(ROOT, "skills")
SRC = os.path.join(ROOT, "sources")


def _parse_yaml_scalar(raw: str):
    """Parse a single-line YAML scalar using only the Python standard library."""
    val = raw.strip()
    if not val:
        return None
    if val[0] == '"':
        dec = json.JSONDecoder()
        try:
            parsed, end = dec.raw_decode(val)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid double-quoted YAML scalar: {val!r}") from exc
        tail = val[end:].strip()
        if tail and not tail.startswith("#"):
            raise ValueError(f"unexpected trailing content in YAML scalar: {val!r}")
        return parsed
    if val[0] == "'":
        chars = []
        i = 1
        closed = False
        while i < len(val):
            if val[i] == "'":
                if i + 1 < len(val) and val[i + 1] == "'":
                    chars.append("'")
                    i += 2
                    continue
                closed = True
                i += 1
                break
            chars.append(val[i])
            i += 1
        if not closed:
            raise ValueError(f"unclosed single-quoted YAML scalar: {val!r}")
        tail = val[i:].strip()
        if tail and not tail.startswith("#"):
            raise ValueError(f"unexpected trailing content in YAML scalar: {val!r}")
        return "".join(chars)

    # Strip inline comment preceded by whitespace on unquoted scalars
    comment = re.search(r"\s+#", val)
    if comment:
        val = val[: comment.start()].rstrip()
    if val in ("null", "Null", "NULL", "~"):
        return None
    if val in ("true", "True", "TRUE"):
        return True
    if val in ("false", "False", "FALSE"):
        return False
    if re.fullmatch(r"[+-]?[0-9]+", val):
        return int(val)
    if re.fullmatch(r"[+-]?(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", val):
        return float(val)
    return val


def parse_yaml_mapping(text: str):
    """Parse a YAML mapping using PyYAML when installed, or a strict stdlib fallback."""
    if yaml is not None:
        return yaml.safe_load(text)

    data = {}
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if line[0].isspace():
            raise ValueError(f"unsupported indented YAML at line {lineno}: {line!r}")
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:(?:\s+(.*)|\s*)$", line)
        if not m:
            raise ValueError(f"invalid YAML mapping entry at line {lineno}: {line!r}")
        key = m.group(1)
        val_raw = m.group(2) if m.group(2) is not None else ""
        data[key] = _parse_yaml_scalar(val_raw)
    return data if data else None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Verify converted references in the secondlife-skills repo."
    )
    parser.add_argument(
        "--require-sources",
        action="store_true",
        help="Fail if git-ignored upstream files in sources/ are absent or cannot be parsed.",
    )
    args = parser.parse_args(argv)

    fails = []
    oks = []
    omitted_sources = []

    def ok(name, cond, detail=""):
        (oks if cond else fails).append(f"{name} {detail}".rstrip())
        if not cond:
            print("FAIL:", name, detail)

    # 1. SKILL.md frontmatter + skill.yaml
    for skill in sorted(os.listdir(SK)):
        d = os.path.join(SK, skill)
        if not os.path.isdir(d):
            continue
        with open(os.path.join(d, "SKILL.md"), encoding="utf-8") as fh:
            txt = fh.read()
        m = re.match(r"^---\r?\n(.*?)\r?\n---\r?\n", txt, re.S)
        ok(f"{skill} frontmatter", bool(m))
        if m:
            try:
                fm = parse_yaml_mapping(m.group(1))
            except Exception as e:
                fm = None
                ok(f"{skill} frontmatter parses", False, str(e))
            if isinstance(fm, dict):
                ok(f"{skill} frontmatter name", fm.get("name") == skill, str(fm.get("name")))
                ok(f"{skill} frontmatter desc", len(str(fm.get("description", ""))) > 20)
            else:
                ok(f"{skill} frontmatter name", False, "not a mapping")
                ok(f"{skill} frontmatter desc", False, "not a mapping")
        try:
            with open(os.path.join(d, "skill.yaml"), encoding="utf-8") as fh:
                y = parse_yaml_mapping(fh.read())
            ok(f"{skill} skill.yaml parses", isinstance(y, dict))
        except Exception as e:
            ok(f"{skill} skill.yaml parses", False, str(e))

    # 2. All markdown: UTF-8, no NUL, balanced fences
    nfiles = 0
    for dp, dn, fn in os.walk(SK):
        for f in fn:
            if not f.endswith(".md"):
                continue
            p = os.path.join(dp, f)
            with open(p, "rb") as fh:
                raw = fh.read()
            nfiles += 1
            try:
                t = raw.decode("utf-8")
            except Exception as e:
                ok(f"{p} utf8", False, str(e))
                continue
            ok(f"{p} utf8", True)
            ok(f"{f} no NUL", b"\x00" not in raw)
            fences = len(re.findall(r"^```", t, re.M))
            ok(f"{f} fences balanced", fences % 2 == 0, f"({fences} fence lines)")
    print(f"markdown files checked: {nfiles}")

    # 3. LSL complete dump: JSON blocks parse + counts vs YAML (when sources/ present)
    lsl_defs_path = os.path.join(SRC, "lsl_definitions.yaml")
    defs = None
    if os.path.exists(lsl_defs_path):
        if yaml is not None:
            with open(lsl_defs_path, encoding="utf-8") as fh:
                defs = yaml.safe_load(fh)
        elif args.require_sources:
            ok(
                "sources/lsl_definitions.yaml parsed",
                False,
                "(PyYAML is required to parse sources/lsl_definitions.yaml)",
            )
        else:
            omitted_sources.append(
                "sources/lsl_definitions.yaml (PyYAML not installed; skipped exact LSL count cross-check)"
            )
    else:
        if args.require_sources:
            ok(
                "sources/lsl_definitions.yaml present",
                False,
                "(missing; required by --require-sources)",
            )
        else:
            omitted_sources.append(
                "sources/lsl_definitions.yaml (git-ignored/not present; skipped exact LSL count cross-check)"
            )

    with open(
        os.path.join(SK, "secondlife_lsl_scripting", "references", "lsl-definitions-complete.md"),
        encoding="utf-8",
    ) as fh:
        comp = fh.read()
    blocks = re.findall(r"```json\n(.*?)```", comp, re.S)
    bad = 0
    for b in blocks:
        try:
            json.loads(b)
        except Exception:
            bad += 1
    ok("lsl-definitions-complete JSON blocks", bad == 0, f"({len(blocks)} blocks, {bad} bad)")
    if isinstance(defs, dict):
        expect = sum(len(v) for k, v in defs.items() if isinstance(v, dict))
        ok(
            "lsl-definitions-complete entry count",
            len(blocks) == expect,
            f"({len(blocks)} vs yaml {expect})",
        )
    else:
        ok("lsl-definitions-complete entry count > 0", len(blocks) > 0, f"({len(blocks)} blocks)")

    # 4. LSL functions/constants counts
    with open(
        os.path.join(SK, "secondlife_lsl_scripting", "references", "lsl-functions.md"),
        encoding="utf-8",
    ) as fh:
        lf = fh.read()
    nf = lf.count("\n## ll")
    with open(
        os.path.join(SK, "secondlife_lsl_scripting", "references", "lsl-constants.md"),
        encoding="utf-8",
    ) as fh:
        lc = fh.read()
    nc = lc.count("\n## ")
    if isinstance(defs, dict):
        ok(
            "lsl-functions count",
            nf == len(defs["functions"]),
            f"({nf} vs {len(defs['functions'])})",
        )
        ok(
            "lsl-constants count",
            nc >= len(defs["constants"]),
            f"({nc} vs {len(defs['constants'])})",
        )
    else:
        ok("lsl-functions count > 0", nf > 0, f"({nf})")
        ok("lsl-constants count > 0", nc > 0, f"({nc})")

    # 5. Message template: messages (when sources/ present) + stubs
    msg_tmpl_path = os.path.join(SRC, "message_template.msg")
    if os.path.exists(msg_tmpl_path):
        with open(msg_tmpl_path, encoding="utf-8") as fh:
            tmpl = fh.read()
        msgs = re.findall(
            r"^\s*([A-Za-z0-9_]+)\s+(Low|Medium|High|Fixed)\s+\S+\s+(Trusted|NotTrusted)\s+(Zerocoded|Unencoded)",
            tmpl,
            re.M,
        )
        ok("template messages parsed", len(msgs) == 483, f"({len(msgs)})")
    elif args.require_sources:
        ok(
            "sources/message_template.msg present",
            False,
            "(missing; required by --require-sources)",
        )
    else:
        omitted_sources.append(
            "sources/message_template.msg (git-ignored/not present; skipped template parse cross-check)"
        )

    for lang in ["typescript", "kotlin", "rust", "csharp"]:
        with open(
            os.path.join(SK, "secondlife_protocol", "references", f"message-stubs-{lang}.md"),
            encoding="utf-8",
        ) as fh:
            st = fh.read()
        n = st.count("\n## ")
        ok(f"stubs-{lang} count", n == 483, f"({n})")
    with open(
        os.path.join(SK, "secondlife_protocol", "references", "udp-messages.md"),
        encoding="utf-8",
    ) as fh:
        udp = fh.read()
    ok("udp-messages count", udp.count("\n## ") >= 483, f"({udp.count(chr(10) + '## ')})")

    # 6. Viewer + Firestorm settings counts vs XML (when sources/ present)
    for srcf, reff, label in [
        ("settings.xml", "viewer-settings.md", "viewer"),
        ("firestorm-settings.xml", "firestorm-settings.md", "firestorm"),
    ]:
        with open(
            os.path.join(SK, "secondlife_viewer_cpp", "references", reff),
            encoding="utf-8",
        ) as fh:
            ref = fh.read()
        rn = ref.count("\n## ")
        src_xml_path = os.path.join(SRC, srcf)
        if os.path.exists(src_xml_path):
            try:
                tree = ET.parse(src_xml_path)
                _m = tree.getroot().find("map")
                n = len([c for c in _m if c.tag == "key"]) if _m is not None else -1
            except Exception as e:
                n = -1
                print("settings xml parse issue", label, e)
            ok(f"{label} settings entries", rn == n, f"(ref {rn} vs xml root settings {n})")
        else:
            ok(f"{label} settings entries > 0", rn > 0, f"(ref {rn})")
            if args.require_sources:
                ok(
                    f"sources/{srcf} present",
                    False,
                    "(missing; required by --require-sources)",
                )
            else:
                omitted_sources.append(
                    f"sources/{srcf} (git-ignored/not present; skipped {label} XML count cross-check)"
                )

    # 7. Code files: language markers
    checks = {
        ("secondlife_protocol", "code-rust.md"): ["ZeroDecode", "Circuit", "LLSD", "Cargo.toml"],
        ("secondlife_protocol", "code-go.md"): ["package", "ZeroDecode", "Circuit"],
        ("secondlife_protocol", "code-python.md"): ["zerocode", "class", "LLSD"],
        ("secondlife_client_libraries", "code-react-typescript.md"): [
            "useEventQueue",
            "LLSD",
            "Circuit",
        ],
        ("secondlife_client_libraries", "code-kotlin.md"): ["LLSD", "Circuit", "suspend"],
        ("secondlife_client_libraries", "code-java-cpp.md"): ["CMakeLists", "LLSD"],
        ("secondlife_client_libraries", "code-csharp.md"): ["GridClient", "LibreMetaverse"],
    }
    for (skill, f), marks in checks.items():
        with open(os.path.join(SK, skill, "references", f), encoding="utf-8") as fh:
            t = fh.read()
        for mk in marks:
            ok(f"{f} contains {mk}", mk in t)
        ok(f"{f} size>50KB", len(t) > 50000, f"({len(t)})")

    # 8. Examples counts
    with open(
        os.path.join(SK, "secondlife_lsl_scripting", "references", "examples-lsl.md"),
        encoding="utf-8",
    ) as fh:
        el = fh.read()
    ok("examples-lsl state_entry scripts", el.count("state_entry") >= 25, f"({el.count('state_entry')})")
    with open(
        os.path.join(SK, "secondlife_client_libraries", "references", "examples-clients.md"),
        encoding="utf-8",
    ) as fh:
        ec = fh.read()
    ok("examples-clients size", len(ec) > 90000, f"({len(ec)})")

    # 9. Catalogues spot checks
    with open(
        os.path.join(SK, "secondlife_opensim_server", "references", "opensim-api.md"),
        encoding="utf-8",
    ) as fh:
        api = fh.read()
    ok("opensim-api size>1MB", len(api) > 1000000, f"({len(api)})")
    with open(
        os.path.join(SK, "secondlife_client_libraries", "references", "libremetaverse-data-model.md"),
        encoding="utf-8",
    ) as fh:
        dm = fh.read()
    ok(
        "libremetaverse-data-model has OSDMap or UUID types",
        ("UUID" in dm and len(dm) > 50000),
        f"({len(dm)})",
    )
    with open(
        os.path.join(SK, "secondlife_protocol", "references", "capabilities.md"),
        encoding="utf-8",
    ) as fh:
        caps = fh.read()
    ok(
        "capabilities covers EventQueueGet+GetTexture",
        all(x in caps for x in ["EventQueueGet", "GetTexture", "FetchInventory2"]),
    )

    # 10. Master index sizes match disk
    with open(
        os.path.join(SK, "secondlife_development", "references", "master-index.md"),
        encoding="utf-8",
    ) as fh:
        idx = fh.read()
    mism = 0
    checked = 0
    for mm in re.finditer(r"`(skills/[^`]+)` — ([\d,]+) bytes", idx):
        p = os.path.join(ROOT, mm.group(1))
        want = int(mm.group(2).replace(",", ""))
        if os.path.exists(p):
            checked += 1
            if abs(os.path.getsize(p) - want) > 2000:
                mism += 1
    ok("master-index sizes", mism == 0, f"({checked} checked, {mism} stale)")

    if omitted_sources:
        print(f"\nNOTE: Omitted {len(omitted_sources)} optional sources/ cross-checks (pass --require-sources to require them):")
        for item in omitted_sources:
            print(" -", item)

    print(f"\nPASS {len(oks)} checks, FAIL {len(fails)}")
    for f in fails:
        print(" -", f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())

