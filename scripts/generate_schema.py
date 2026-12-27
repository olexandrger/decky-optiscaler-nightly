#!/usr/bin/env python3
"""Generate option metadata for every OptiScaler.ini key.

OptiScaler ships a self-documenting INI: each key is preceded by comment lines
describing it, where the LAST comment line is a type spec such as
``true or false - Default (auto) is false`` or
``nofg, dlssg, nukems, fsrfg, upscaler, fsrfg30 - Default (auto) is nofg``.

This script turns that into structured metadata consumed by both the Python
backend and the TypeScript frontend, so we never hand-maintain 288 options.
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REFERENCE_INI = ROOT / "defaults" / "OptiScaler.reference.ini"

# Keys whose value is a virtual key code rather than a plain number.
KEYCODE_KEYS = {"ShortcutKey", "FpsShortcutKey", "FpsCycleShortcutKey", "FGShortcutKey"}

DEFAULT_RE = re.compile(r"-?\s*Default\s*(?:\(auto\))?\s*is\s*(.+)$", re.IGNORECASE)
RANGE_RE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?)\s*(?:to|-|–)\s*(-?\d+(?:\.\d+)?)\s*$", re.IGNORECASE
)
FROM_RANGE_RE = re.compile(
    r"^\s*From\s+(-?\d+(?:\.\d+)?)\s+to\s+(-?\d+(?:\.\d+)?)\s*$", re.IGNORECASE
)
BETWEEN_RE = re.compile(
    r"value range between\s+(-?\d+(?:\.\d+)?)\s+and\s+(-?\d+(?:\.\d+)?)", re.IGNORECASE
)
# "0 = Trace / 1 = Debug"  or  "0 = FSR 4.0.2 | 1 = FSR 3.1.5"
NUM_CHOICE_RE = re.compile(r"(-?\d+)\s*=\s*([^/|]+?)(?=\s*(?:[/|]|$))")
# ...and "0 = A, 1 = B, 2 = C", which puts no "/" or "|" between its entries at
# all. FSR.Fsr4Preset is written that way, and the pattern above stops after the
# first entry and swallows the other five into its label — a closed set of two
# values, "1", "3", "4" and "5" rejected by schema.valid(), and the Advanced
# dropdown offering a preset that breaks FSR 4 on a game that is upscaling.
# Turning the comma into the separator the pattern already knows keeps one code
# path for both forms and leaves every other line byte-identical.
COMMA_ENTRY_RE = re.compile(r",\s*(?=-?\d+\s*=)")
ENUM_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.]+$")


def split_spec(line):
    """Split a spec comment into (value-part, default-part)."""
    m = DEFAULT_RE.search(line)
    if not m:
        return line.strip(), None
    return line[: m.start()].rstrip(" -\t"), m.group(1).strip().rstrip(".")


def strip_parens(text):
    """Remove parenthetical asides: 'fsr22 (native DX11)' -> 'fsr22'."""
    out, depth = [], 0
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            out.append(ch)
    return "".join(out)


def split_top_level(text):
    """Split on commas that are not inside parentheses."""
    parts, depth, current = [], 0, []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return [p.strip() for p in parts if p.strip()]


def parse_enum(value_part):
    """Parse 'a (note), b, c' or 'a, b or c' into (tokens, {token: label})."""
    pieces = split_top_level(value_part)
    if len(pieces) < 2:
        return None
    # 10.x also writes "rcas, da, das, baba or opti - Default (auto) is rcas".
    last = re.match(r"^([A-Za-z0-9_.]+)\s+or\s+([A-Za-z0-9_.]+)$", pieces[-1])
    if last:
        pieces = pieces[:-1] + [last.group(1), last.group(2)]
    tokens, labels = [], {}
    for piece in pieces:
        m = re.match(r"^([A-Za-z0-9_.]+)\s*(?:\((.+)\))?$", piece)
        if not m:
            return None
        token, note = m.group(1), m.group(2)
        if token in tokens:
            return None
        tokens.append(token)
        if note:
            labels[token] = f"{token} — {note.strip()}"
    if not all(ENUM_TOKEN_RE.match(t) for t in tokens):
        return None
    return tokens, labels


def normalize_default(text):
    """'0 = Trace' -> '0';  '0 - FSR4 for RDNA4...' -> '0'."""
    if not text:
        return "auto"
    t = text.strip()
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*[-=]", t)
    if m:
        return m.group(1)
    m = re.match(r"^(-?\d+(?:\.\d+)?)$", t)
    if m:
        return m.group(1)
    first = t.split()[0].strip(".,")
    if re.fullmatch(r"-?\d+(?:\.\d+)?", first):
        return first
    if first.lower() in ("true", "false", "auto", "disabled"):
        return first.lower()
    return t


# "... | 3 = Detailed + Graph | 4 Full | 5 Full + Graph": an entry of a "|"
# list written without its "=" (Menu.FpsOverlayType). Without this the list
# ended at 3 and schema.valid() refused the overlay types 4 to 7.
MISSING_EQUALS_RE = re.compile(r"(^|\|)\s*(-?\d+)\s+(?=[^\s=|][^=|]*(?:\||$))")


def _choice_pairs(line):
    line = COMMA_ENTRY_RE.sub(" |", line)
    if "|" in line:
        line = MISSING_EQUALS_RE.sub(lambda m: f"{m.group(1)} {m.group(2)} = ", line)
    return NUM_CHOICE_RE.findall(line)


def find_numeric_choices(comments):
    """Find a '0 = A / 1 = B' style enumeration, and the lines it takes.

    The list may go on over the next lines ("; 7 = Custom" under
    Menu.FpsOverlayType's "0 = Just FPS | ... | 6 = Low latency timings").
    """
    for at, line in enumerate(comments):
        if "=" not in line:
            continue
        pairs = _choice_pairs(line)
        if len(pairs) < 2:
            continue
        used = [line]
        for more in comments[at + 1:]:
            extra = _choice_pairs(more) if "=" in more else []
            if not extra or any(p[0] in {q[0] for q in pairs} for p in extra):
                break
            pairs += extra
            used.append(more)
        opts = [p[0] for p in pairs]
        labels = {p[0]: p[1].strip().rstrip(".,") for p in pairs}
        if len(set(opts)) == len(opts):
            return opts, labels, used
    return None


# OptiScaler 10 lets the upscaler keys name a custom upscaler as well as a
# built-in backend, and says so on a line of its own -- sometimes after the
# "- Default (auto) is" spec, sometimes between the backend list and a bare
# "Default (auto) is ..." line. Neither shape is a value spec. The wording
# moves between nightlies ("or the name of a folder in the 'custom' folder",
# then from 2026-11-13 "or the name of a custom upscaler: a folder ... or one
# registered by an ASI plugin" and "... with 'ffx' or 'dlss', run through
# dx11on12"), so match only the stable opening.
CUSTOM_FOLDER_RE = re.compile(r"^or the name of\b", re.I)


def custom_notes(comments):
    """The custom-upscaler note's lines, in order.

    A line ending in a comma goes on in the next one (VulkanUpscaler since
    2026-12-27: "... if it has no Vulkan support)," / "the first one it has is
    used"); left behind, that rest was put in front of the note. The line that
    states the default is the spec, never part of the note.
    """
    notes, going_on = [], False
    for line in comments:
        if CUSTOM_FOLDER_RE.match(line.strip()) or (going_on and not DEFAULT_RE.search(line)):
            notes.append(line)
            going_on = line.rstrip().endswith(",")
        else:
            going_on = False
    return notes


def infer(key, comments):
    """Infer {type, options, min, max, default} for a key from its comments."""
    asides = custom_notes(comments)
    if asides:
        comments = [c for c in comments if c not in asides]
        # A spec line that only states the default borrows the value list from
        # the line above it.
        if len(comments) >= 2:
            value_only, default_only = split_spec(comments[-1])
            if default_only and not value_only.strip():
                comments = comments[:-2] + [comments[-2].rstrip(" -") + " - " + comments[-1].strip()]
        info, keep = infer(key, comments)
        return info, keep + asides

    # The spec is the line that states the default. 0.9.x always put it last;
    # 10.x sometimes adds a note after it (UpscalerIndex: "Custom upscalers use
    # UpscalerIndex in a section named after their folder"), which would
    # otherwise be read as the spec and lose the default. Move such trailing
    # notes in front of the spec so they still reach the description.
    stated = [i for i, c in enumerate(comments) if DEFAULT_RE.search(c)]
    # Keycodes keep their 0.9.x handling (the UI shows the key, not a default).
    if key not in KEYCODE_KEYS and stated and stated[-1] != len(comments) - 1:
        i = stated[-1]
        comments = comments[:i] + comments[i + 1:] + [comments[i]]

    spec = comments[-1] if comments else ""
    value_part, default_part = split_spec(spec)
    low = value_part.lower().strip()

    info = {"default": normalize_default(default_part)}

    if key in KEYCODE_KEYS:
        info["type"] = "keycode"
        return info, comments[:-1] if default_part or low else comments

    choices = find_numeric_choices(comments)

    if low.startswith("true or false") and not (
        choices and info["default"] not in ("true", "false", "auto")
    ):
        info["type"] = "bool"
        return info, comments[:-1]

    # Numeric choice lists such as LogLevel / UpscalerIndex live in an earlier
    # comment line, so scan the whole block before falling through.
    if choices:
        opts, labels, used = choices
        info["type"] = "enum"
        info["options"] = opts
        info["optionLabels"] = labels
        keep = [c for c in comments if c not in used
                and (not NUM_CHOICE_RE.search(c) or len(NUM_CHOICE_RE.findall(c)) < 2)]
        if default_part and keep and keep[-1] is spec:
            keep = keep[:-1]
        return info, keep

    enum = parse_enum(value_part)
    if enum:
        tokens, labels = enum
        info["type"] = "enum"
        info["options"] = tokens
        if labels:
            info["optionLabels"] = labels
        return info, comments[:-1]

    m = BETWEEN_RE.search(spec)
    if m:
        lo, hi = m.group(1), m.group(2)
        info["type"] = "float" if ("." in lo or "." in hi) else "int"
        info["min"] = float(lo) if info["type"] == "float" else int(lo)
        info["max"] = float(hi) if info["type"] == "float" else int(hi)
        return info, comments[:-1]

    m = RANGE_RE.match(low) or FROM_RANGE_RE.match(value_part)
    if m:
        lo, hi = m.group(1), m.group(2)
        is_float = "." in lo or "." in hi
        info["type"] = "float" if is_float else "int"
        info["min"] = float(lo) if is_float else int(lo)
        info["max"] = float(hi) if is_float else int(hi)
        return info, comments[:-1]

    if "max float" in low or low.startswith("float") or low.startswith("0.0 to infinite"):
        info["type"] = "float"
        m2 = re.match(r"^(-?\d+(?:\.\d+)?)\s+to\s+max float", low)
        if m2:
            info["min"] = float(m2.group(1))
        return info, comments[:-1]

    if low.startswith("uint") or "integer value" in low or low.startswith("int"):
        info["type"] = "int"
        if "> 0" in low or "above" in low:
            info["min"] = 1
        elif low.startswith("uint"):
            info["min"] = 0
        return info, comments[:-1]

    # A bare "Default (auto) is false" with no value spec is still a boolean.
    if info["default"] in ("true", "false"):
        info["type"] = "bool"
        return info, comments[:-1]

    info["type"] = "string"
    keep = comments[:-1] if default_part else comments
    return info, keep


def humanize(key):
    """FGInput -> 'FG Input', HUDFixExtended -> 'HUD Fix Extended'."""
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key)
    s = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", s)
    return s.replace("_", " ").strip()


def parse_ini(path):
    options = []
    section = None
    buf = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            buf = []
            continue
        if line.startswith(";"):
            c = line.lstrip(";").strip()
            if c and set(c) <= set("- "):   # decorative divider
                continue
            if c:
                buf.append(c)
            continue
        if "=" in line and section:
            key = line.split("=", 1)[0].strip()
            if not buf and options and options[-1]["section"] == section:
                # Grouped keys (RectTop, AccentColorG, QualityRatio*, ...) document
                # only the first member; reuse the sibling's inferred metadata.
                prev = options[-1]
                info = {k: v for k, v in prev.items()
                        if k in ("type", "options", "optionLabels", "min", "max")}
                info["default"] = "auto"
                desc = []
                info["inheritedFrom"] = prev["key"]
            else:
                info, desc = infer(key, buf)
            options.append(
                {
                    "section": section,
                    "key": key,
                    "label": humanize(key),
                    "description": " ".join(desc).strip(),
                    **info,
                }
            )
            buf = []
    return options


def main():
    if not REFERENCE_INI.exists():
        sys.exit(f"missing reference ini: {REFERENCE_INI}")
    options = parse_ini(REFERENCE_INI)

    banner = (
        "# AUTO-GENERATED by scripts/generate_schema.py from defaults/"
        "OptiScaler.reference.ini\n# Do not edit by hand.\n"
    )
    py_out = ROOT / "py_modules" / "optiscaler" / "schema_generated.py"
    py_out.write_text(
        banner + "\nOPTIONS = " + json.dumps(options, indent=4) + "\n", encoding="utf-8"
    )

    ts_banner = (
        "// AUTO-GENERATED by scripts/generate_schema.py from defaults/"
        "OptiScaler.reference.ini\n// Do not edit by hand.\n"
        "import type { OptionMeta } from \"../types\";\n\n"
    )
    ts_out = ROOT / "src" / "config" / "generatedSchema.ts"
    ts_out.parent.mkdir(parents=True, exist_ok=True)
    ts_out.write_text(
        ts_banner
        + "export const GENERATED_OPTIONS: OptionMeta[] = "
        + json.dumps(options, indent=2)
        + ";\n",
        encoding="utf-8",
    )

    by_type = {}
    for o in options:
        by_type[o["type"]] = by_type.get(o["type"], 0) + 1
    print(f"{len(options)} options from {len(set(o['section'] for o in options))} sections")
    print("  types:", dict(sorted(by_type.items(), key=lambda kv: -kv[1])))


if __name__ == "__main__":
    main()
