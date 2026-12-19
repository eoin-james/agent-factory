"""The one parser for an area's site file, factory.md (the recipe and its `settings:`). Standard library only; load by path.

Every script that reads the site file for a decision (recipe-check, item-check, site-run, factory-config,
lib/kinds.py) calls load() and nothing else reads the raw text. The text always comes from the trusted repo's
main (lib/sitefile.py), never from a working tree. Strict: anything odd raises RecipeError.
"""

import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

_spec = importlib.util.spec_from_file_location("ontology", Path(__file__).resolve().parent.parent / "core" / "ontology.py")
ontology = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ontology)

FRONT_KEYS = ("site", "version", "words", "approvals", "budget", "keeps_working", "prepare", "settings", "scan_deny")
DENY_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._@+-]{1,79}")  # a scan_deny word or phrase (finish push-pr, lib/scan.py)
MAX_DENY_WORDS = 200
SETTING = re.compile(r"[a-z_]+(\.[a-z_-]+)?")  # send_backs, models.builder, stage_minutes.checking-item


# Item 27d: keys the site file may never hold, whatever their value. Checked before "unknown key", so the refusal says
# why. The wall is built by code only; the plugin is pinned per area (factory-install --area); floors live in the plugin.
CODE_ONLY = {
    "wall": "the wall is built by code only (lib/wall.py)",
    "sandbox": "the wall is built by code only (lib/wall.py)",
    "permissions": "the wall is built by code only (lib/wall.py)",
    "deny": "the wall is built by code only (lib/wall.py)",
    "allow": "the wall is built by code only (lib/wall.py)",
    "plugin": "the plugin version is pinned per area by its owner (factory-install --area), never by the site file",
    "floor": "the floors live in the plugin (core/ontology.yaml); the site file cannot set or lower one",
    "floors": "the floors live in the plugin (core/ontology.yaml); the site file cannot set or lower one",
}


def code_only(key):
    """Why `key` (a front-matter key or a setting name) may never be in the site file, or ''. Its first part (before
    any '.', '_' or '-', any case) decides: wall, sandbox.enabled, plugin_version, Floors.send_backs_max ..."""
    head = re.split(r"[._\- ]", str(key).strip().lower(), maxsplit=1)[0]
    why = CODE_ONLY.get(head, "")
    return f"{key!r} may not be in factory.md: {why}" if why else ""


class RecipeError(ValueError):
    """The recipe is not well formed; the message is one plain line."""


@dataclass(frozen=True)
class Kind:
    name: str
    checks: str
    for_line: str
    text: str


@dataclass(frozen=True)
class Stage:
    """An area's own stage (## Stages, item 24b): it runs after the core stage it refines, never instead of one."""

    name: str
    after: str  # the core stage it refines: building or checking-work
    role: str  # agent (a checker-like session with the stage's checks) or person (held needs-stage until approved)
    checks: str  # what it looks at, as written (data for the agent or the person)

    @property
    def key(self):
        """Its name in the journal and the run record: '<core stage>/<name>'."""
        return f"{self.after}/{self.name}"


@dataclass(frozen=True)
class Recipe:
    text: str  # the raw text as read (what is hashed and shown to agents)
    site: str
    version: str
    words: dict = field(default_factory=dict)  # core word -> site word (may be '' if the recipe left it empty)
    approvals: dict = field(default_factory=dict)  # action -> level, as written
    keeps_working: list = field(default_factory=list)
    kinds: dict = field(default_factory=dict)  # name -> Kind
    extra_rules: str = ""
    settings: dict = field(default_factory=dict)  # setting -> value, as written (bin/factory-config checks the values)
    rules: tuple = ()  # the area's plain rules (## Conventions "- Rule:" lines), as written: data for the agents
    deny_paths: tuple = ()  # the area's own deny globs (## Deny paths); the core's floor is added by lib/denypaths.py
    stages: tuple = ()  # the area's own stages (## Stages), in file order: Stage
    every_kind: str = ""  # the Checks of '### Every kind': added to every kind's Checks
    scan_deny: tuple = ()  # front matter scan_deny: words the push-pr scan holds on (lib/scan.py), as written
    prepare: tuple = ()  # the prepare command's argv (prepare_argv), or () for none: site-run runs it OUTSIDE the wall


def _check_chars(text):
    """One rule: every character is printable ASCII (0x20-0x7E) or a tab. Anything else is refused, naming the line and
    the character (U+XXXX): controls, DEL, lookalikes, invisible or "printable" fillers (U+034F, U+3164), every
    non-ASCII letter. What a person sees of the file is then all there is. Only \\n ends a line; a \\r just before it
    is dropped (CRLF files)."""
    lines = text.split("\n")
    for n, ln in enumerate(lines, 1):
        if n < len(lines):  # only a \r followed by \n is a line end; a last-line \r is refused below
            ln = ln.removesuffix("\r")
        if m := next((c for c in ln if c != "\t" and not " " <= c <= "~"), None):
            raise RecipeError(f"line {n}: a character that is not printable ASCII or a tab (U+{ord(m):04X}) is not allowed in factory.md")


_HEAD = re.compile(r"^(#{1,6})(?!#)[ \t]*(.*?)[ \t]*$")
_CHECKS = re.compile(r"^[-*]\s*Checks:[ \t]*(.*)$")
_LABEL = re.compile(r"^[-*]\s*[A-Za-z ]+:")


def _lines(body):
    """[(is_fenced, text)] for the body. Refuses an unclosed comment or code fence, and a stray --- line."""
    body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
    if "<!--" in body:
        raise RecipeError("an HTML comment (<!--) is never closed")
    out, fence = [], None
    for raw in body.split("\n"):
        mark = raw.strip()[:3]
        if fence is None and mark in ("```", "~~~"):
            fence = mark
            out.append((True, raw))
        elif fence is not None:
            out.append((True, raw))
            if raw.strip().startswith(fence):
                fence = None
        else:
            if raw.rstrip() == "---":
                raise RecipeError("a second --- line below the front matter (only one front matter block is allowed)")
            out.append((False, raw))
    if fence is not None:
        raise RecipeError("a code fence (```) is never closed")
    return out


SECTIONS = {"denypaths": "Deny paths", "denypath": "Deny paths", "conventions": "Conventions", "convention": "Conventions",
            "stages": "Stages", "stage": "Stages"}  # fmt: skip
EVERY = ("everykind", "everykinds", "allkinds")
_INDENTED_HEAD = re.compile(r"^ {1,3}#{1,6}(\s|$)")
_NESTED_HEAD = re.compile(r"^ {0,3}((>[ \t]?)+|([-*+]|\d+[.)])[ \t]+(>[ \t]?)*)#{1,6}(\s|$)|<[hH][1-6][\s>]")  # quote/list/HTML heading
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")  # under a text line, Markdown makes that line a heading


def _heading_rules(level, text, cur):
    """A heading that would be read as a section, a stage list or every-kind Checks only if written exactly is refused
    when it is not exactly that (at any level): a near miss would be silently ignored, and a gate with it."""
    near = re.sub(r"[^a-z]", "", text.lower())
    if near in SECTIONS and (level, text) != (2, SECTIONS[near]):
        raise RecipeError(f"'{'#' * level} {text}' is not read: write '## {SECTIONS[near]}' exactly")
    if level == 2 and "stage" in near and text != "Stages":
        raise RecipeError(f"'## {text}' is not read: the area's stages go under '## Stages' exactly")
    if near in EVERY and (level, text, cur) != (3, "Every kind", "Kinds of work"):
        raise RecipeError(f"'{'#' * level} {text}' is not read: write '### Every kind' exactly, under '## Kinds of work'")


def _sections(lines):
    """({level-2 title: [lines]}, {kind name: [lines]}, {stage name: [lines]}). A heading of level 1 or 2 ends a
    section; ### starts a kind (under ## Kinds of work) or a stage (under ## Stages)."""
    sections, kinds, stages, cur, kind = {}, {}, {}, None, None
    prev = (True, "")
    for fenced, ln in lines:
        if not fenced and _INDENTED_HEAD.match(ln):
            raise RecipeError(f"{ln.strip()[:80]!r}: a heading starts at the line's first character (no spaces before #)")
        if not fenced and _NESTED_HEAD.match(ln):
            raise RecipeError(
                f"{ln.strip()[:80]!r}: a heading inside a quote or a list item is not read: write headings at the line's start"
            )
        if not fenced and _SETEXT.match(ln) and not prev[0] and prev[1].strip():
            raise RecipeError(
                f"{prev[1].strip()[:80]!r} underlined with {ln.strip()[:1]!r}: setext headings are not read: write headings with #"
            )
        prev = (fenced, ln)
        m = None if fenced else _HEAD.match(ln)
        if m:
            _heading_rules(len(m.group(1)), m.group(2), cur)
        if m and len(m.group(1)) <= 2:
            kind = None
            if len(m.group(1)) == 2:
                cur = m.group(2)
                if cur in ("Kinds of work", "Extra rules", "Conventions", "Deny paths", "Stages") and cur in sections:
                    raise RecipeError(f"the recipe has more than one '## {cur}' section")
                sections[cur] = []
            else:
                cur = None
        elif m and len(m.group(1)) == 3 and cur == "Kinds of work":
            name = m.group(2)
            if not name:
                raise RecipeError("a '###' kind heading has no name")
            if name.lower() in {k.lower() for k in kinds}:
                raise RecipeError(f"kind {name!r} appears twice (names are compared without regard to case)")
            kind = kinds[name] = []
        elif m and len(m.group(1)) == 3 and cur == "Stages":
            name = m.group(2)
            if name.lower() in {s.lower() for s in stages}:
                raise RecipeError(f"## Stages: the stage {name!r} appears twice (names are compared without regard to case)")
            kind = stages[name] = []
        elif kind is not None:
            kind.append((fenced, ln))
        elif cur is not None:
            sections[cur].append((fenced, ln))
    return sections, kinds, stages


def _kind(name, lines):
    checks, for_line, in_checks = [], "", False
    for fenced, ln in lines:
        m = None if fenced else _CHECKS.match(ln)
        if m:
            in_checks = True
            checks.append(m.group(1))
        elif in_checks and not fenced and _LABEL.match(ln):
            in_checks = False
        elif in_checks:
            checks.append(ln)
        if not fenced and not for_line and (f := re.match(r"^[-*]\s*For:[ \t]*(.*)$", ln)):
            for_line = f.group(1).strip()
    text = "\n".join(ln for _, ln in lines)
    checks = "\n".join(checks).strip()
    if not re.search(r"[^\W\d_]", checks):
        raise RecipeError(f"kind {name!r}: no Checks (add a '- Checks:' line with words saying what the checker looks at)")
    return Kind(name, checks, for_line, text)


AREA_WORD = re.compile(r"[A-Za-z][A-Za-z0-9-]{0,39}")  # one word: letters, digits, hyphens (shown in messages as is)
GLOB_CHARS = re.compile(r"[A-Za-z0-9._@+=*?/-]+")  # no space, comma, bracket, brace, backslash: plain, and safe in a tool rule
_WORD_LINE = re.compile(r"^[-*][ \t]+Word:[ \t]*([^=]*?)[ \t]*=[ \t]*(.*?)[ \t]*$")
_RULE_LINE = re.compile(r"^[-*][ \t]+Rule:[ \t]*(.*?)[ \t]*$")
_DENY_LINE = re.compile(r"^[-*][ \t]+`?([^`]*?)`?[ \t]*$")


REFINES = ("building", "checking-work")  # the core stages an added stage may follow (it refines them)
ROLES = ("agent", "person")
MAX_STAGES = 8
_STAGE_LABEL = re.compile(r"^[-*][ \t]+([A-Za-z][A-Za-z ]*?)[ \t]*:[ \t]*(.*?)[ \t]*$")
CORE_FIXED = "the core stages and their order stay as they are: an area adds stages after building or checking-work, never removes, renames, skips or reorders a core one"


def _stage(o, name, lines):
    """One '### <name>' under '## Stages': '- After: building|checking-work', '- Role: agent|person', '- Checks: <text>'
    (more lines may follow Checks). Anything else is refused: there is no Before, Replaces or Skip (CORE_FIXED)."""
    where = f"## Stages: {name!r}"
    if not AREA_WORD.fullmatch(name):
        raise RecipeError(f"{where}: a stage name is one word of letters, digits or hyphens")
    if clash := reserved(o).get(name.lower()):
        raise RecipeError(f"{where} is a core {clash}: {CORE_FIXED}")
    got, checks, in_checks = {}, [], False
    for fenced, ln in lines:
        m = None if fenced else _STAGE_LABEL.match(ln)
        if m and m.group(1) in ("After", "Role", "Checks"):
            if m.group(1) in got:
                raise RecipeError(f"{where}: '- {m.group(1)}:' is given twice")
            got[m.group(1)], in_checks = m.group(2), m.group(1) == "Checks"
            if in_checks:
                checks.append(m.group(2))
        elif m:
            raise RecipeError(f"{where}: '- {m.group(1)}:' is not read (a stage has only After, Role and Checks): {CORE_FIXED}")
        elif in_checks:
            checks.append(ln)
        elif ln.strip():
            raise RecipeError(f"{where}: {ln.strip()[:80]!r} is not an '- After:', '- Role:' or '- Checks:' line")
    after, role, text = got.get("After", ""), got.get("Role", ""), "\n".join(checks).strip()
    if after not in REFINES:
        why = "is not a core stage" if after not in [*o["lanes"], *o["side"]] else "is fixed (nothing is added after it)"
        raise RecipeError(f"{where}: '- After: {after}' {why}: write '- After: building' or '- After: checking-work' ({CORE_FIXED})")
    if role not in ROLES:
        raise RecipeError(f"{where}: '- Role: {role}': write '- Role: agent' or '- Role: person'")
    if role == "agent" and not re.search(r"[A-Za-z]", text):
        raise RecipeError(f"{where}: an agent stage needs '- Checks:' with words saying what it looks at")
    return Stage(name, after, role, text)


def _stages(o, sections, raw):
    """The area's stages in file order; nothing but blank lines may sit between '## Stages' and its first '###'."""
    if any(ln.strip() for _, ln in sections.get("Stages", [])):
        raise RecipeError(f"## Stages: write each stage under its own '### <name>' heading ({CORE_FIXED})")
    if len(raw) > MAX_STAGES:
        raise RecipeError(f"## Stages: at most {MAX_STAGES} stages")
    return tuple(_stage(o, n, ls) for n, ls in raw.items())


def core_terms(o):
    """The core terms an area may give its own word: the core words and the core actions (ship -> merge)."""
    return [*o["words"], *o["actions"]]


def reserved(o):
    """Lower-case core names an area word may not take -> what kind of name it is."""
    out = {}
    for kind, names in (("word", o["words"]), ("stage", [*o["lanes"], *o["side"]]), ("held reason", o["held_reasons"]),
                        ("level", o["levels"]), ("action", o["actions"])):  # fmt: skip
        for n in names:
            out.setdefault(str(n).lower(), kind)
    return out


def check_glob(p, where="## Deny paths"):
    """One deny-path glob, as docs/site-recipe.md says: relative to the area's root, '/'-separated, '*' and '?' within
    one name, '**' (a whole name) for any number of folders. Refused: empty, absolute, '..' or '.', an empty name, a
    '!' (an area adds deny paths, never removes one), '**' inside a name, and any character outside GLOB_CHARS."""
    if not p:
        raise RecipeError(f"{where}: an empty pattern")
    if p.startswith(("/", "~")):
        raise RecipeError(f"{where}: {p!r} is absolute: write it relative to the area's root (e.g. infra/**)")
    if p.startswith("!"):
        raise RecipeError(f"{where}: {p!r}: a '!' pattern would remove a deny path; an area can only add them")
    if not GLOB_CHARS.fullmatch(p):
        raise RecipeError(f"{where}: {p!r}: only letters, digits, . _ - @ + = / * ? are allowed (no spaces, [ ] {{ }} , or \\)")
    for part in p.removesuffix("/").split("/"):
        if part in ("", ".", ".."):
            raise RecipeError(f"{where}: {p!r}: an empty, '.' or '..' part is not allowed")
        if "**" in part and part != "**":
            raise RecipeError(f"{where}: {p!r}: '**' must be a whole part (like infra/** or **/secrets)")
    return p.removesuffix("/")


def check_word(o, term, word, where, used):
    """The one rule for an area's word for a core term, in front-matter words: and in ## Conventions alike (recipe-check
    and load both call it): the term is a core term, given once; the word is one word (AREA_WORD); it is no core name
    (word, stage, held reason, level, action) other than the term itself in any case ('merge = merge' is allowed); and
    no two terms share a word. used: {lower-case word: term}, filled in. Raises RecipeError."""
    if term not in core_terms(o):
        raise RecipeError(f"{where}: {term!r} is not a core term (core terms: {', '.join(core_terms(o))})")
    if not word:
        raise RecipeError(f"{where}: {term!r} has no site word")
    if not isinstance(word, str) or not AREA_WORD.fullmatch(word):
        raise RecipeError(f"{where}: the word for {term} is {word!r}: one word of letters, digits or hyphens")
    if term in used.values():
        raise RecipeError(f"{where}: {term} is given a word twice")
    clash = reserved(o).get(word.lower())
    if clash and word.lower() != term:
        raise RecipeError(f"{where}: the word {word!r} for {term} is a core {clash}: pick another")
    if word.lower() in used:
        raise RecipeError(f"{where}: {word!r} is the word for both {used[word.lower()]} and {term}")
    used[word.lower()] = term
    return word


def _conventions(lines, o, used):
    """({core term: area word}, [rule]) from '## Conventions'. Every line is '- Word: <core term> = <area word>' or
    '- Rule: <text>' (or blank). Each word is checked by check_word (used: the front matter's words, filled in)."""
    words, rules = {}, []
    for fenced, ln in lines:
        if not ln.strip():
            continue
        w = None if fenced else _WORD_LINE.match(ln)
        r = None if fenced else _RULE_LINE.match(ln)
        if w:
            words[w.group(1)] = check_word(o, w.group(1), w.group(2), "## Conventions", used)
        elif r:
            if not re.search(r"[A-Za-z]", r.group(1)):
                raise RecipeError("## Conventions: a '- Rule:' line has no words")
            rules.append(r.group(1))
        else:
            raise RecipeError(f"## Conventions: {ln.strip()[:80]!r} is not '- Word: <core term> = <area word>' or '- Rule: <text>'")
    return words, rules


def _deny(lines):
    """The area's deny globs from '## Deny paths': one '- <glob>' per line (backticks allowed), checked by check_glob."""
    out = []
    for fenced, ln in lines:
        if not ln.strip():
            continue
        m = None if fenced else _DENY_LINE.match(ln)
        if not m:
            raise RecipeError(f"## Deny paths: {ln.strip()[:80]!r} is not a '- <glob>' line")
        p = check_glob(m.group(1))
        if p not in out:
            out.append(p)
    return tuple(out)


# The prepare step (decision 2026-12-18-prepare-step): one frozen lock-file install, run by site-run outside the wall in
# each fresh clone of the trusted main. Only `uv sync` with --frozen or --locked and the flags below: nothing that
# updates the lock, adds a package, names an index, a file or another project, or runs a shell. Not npm or pip (uv only).
PREPARE_FLAGS = ("--frozen", "--locked", "--dev", "--no-dev", "--only-dev", "--all-extras", "--all-groups", "--no-default-groups",
                 "--no-install-project", "--no-editable", "--inexact", "--exact", "--all-packages", "--compile-bytecode",
                 "-q", "--quiet")  # fmt: skip
PREPARE_VALUE_FLAGS = ("--extra", "--no-extra", "--group", "--no-group", "--only-group", "--package")  # each takes one name
_PREPARE_TOKEN = re.compile(r"[A-Za-z0-9._=-]+")
_PREPARE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def prepare_argv(value):
    """The argv of a `prepare:` value, or RecipeError saying why it is refused. The one rule: 'uv sync', --frozen or
    --locked, every other word one of PREPARE_FLAGS or '<PREPARE_VALUE_FLAGS> <name>' ('=<name>' too). Plain words only
    (letters, digits, . _ = -): no quote, $, ;, |, &, <, >, / or space inside a word, so nothing is a path or a shell."""
    where = "prepare:"
    if not isinstance(value, str) or not value.strip():
        raise RecipeError(f"{where} must be one command on the same line, e.g. 'prepare: uv sync --frozen'")
    words = value.split()
    if bad := next((w for w in words if not _PREPARE_TOKEN.fullmatch(w)), None):
        raise RecipeError(f"{where} {bad!r}: only plain words (letters, digits, . _ = -) are allowed: no shell, no paths")
    if words[:2] != ["uv", "sync"]:
        raise RecipeError(f"{where} {value.strip()!r}: only 'uv sync' with --frozen or --locked is allowed (a frozen lock-file install)")
    if not {"--frozen", "--locked"} & set(words):
        raise RecipeError(f"{where} add --frozen or --locked: the install must use the committed uv.lock as is, never update it")
    i = 2
    while i < len(words):
        w = words[i]
        flag, eq, name = w.partition("=")
        if w in PREPARE_FLAGS:
            i += 1
            continue
        if flag in PREPARE_VALUE_FLAGS:
            name = name if eq else (words[i + 1] if i + 1 < len(words) else "")
            if not _PREPARE_NAME.fullmatch(name):
                raise RecipeError(f"{where} {flag} needs a name (letters, digits, . _ -)")
            i += 1 if eq else 2
            continue
        raise RecipeError(f"{where} {w!r} is not allowed (allowed: {', '.join(PREPARE_FLAGS + PREPARE_VALUE_FLAGS)})")
    return tuple(words)


def _front(lines):
    """(front matter lines, body text). The first line must be '---'; the next '---' line closes it."""
    if not lines or lines[0].rstrip() != "---":
        raise RecipeError("factory.md has no front matter (a --- block with site: and version:)")
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            return lines[1:i], "\n".join(lines[i + 1 :])
    raise RecipeError("the front matter is not closed (no second --- line)")


def load(text):
    """Parse a recipe once. Returns a Recipe or raises RecipeError."""
    if text.startswith("\ufeff"):
        raise RecipeError("factory.md starts with a byte order mark (BOM): save it as plain UTF-8")
    _check_chars(text)
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    front, body = _front(lines)
    for ln in front:
        if ln.lstrip().startswith("##"):
            raise RecipeError(f"a heading inside the front matter: {ln.strip()!r} (kinds go below the closing ---)")
    try:
        fm = ontology.parse("\n".join(front), "recipe front matter")
    except ValueError as e:
        raise RecipeError(str(e)) from None
    for key in ("site", "version"):
        if not fm.get(key) or not isinstance(fm[key], str):
            raise RecipeError(f"missing {key}")
    for key in fm:
        if code_only(key):
            raise RecipeError(code_only(key))
        if key not in FRONT_KEYS:
            raise RecipeError(f"unknown front-matter key {key!r} (allowed: {', '.join(FRONT_KEYS)})")
    words = fm.get("words") or {}
    approvals = fm.get("approvals") or {}
    if not isinstance(words, dict):
        raise RecipeError("words: must be 'core word: site word' lines")
    if not isinstance(approvals, dict):
        raise RecipeError("approvals: must be 'action: level' lines")
    if "budget" in fm and not getattr(sys, "_factory_budget_noted", False):  # an old recipe: say so once a process
        sys._factory_budget_noted = True  # on sys: a second copy of this module in the process sees it too
        print("budget: is no longer used (no item caps); it is ignored", file=sys.stderr)
    keeps = fm.get("keeps_working") or []
    if not isinstance(keeps, list):
        raise RecipeError("keeps_working: must be a list of commands ('- command' lines)")
    scan_deny = fm.get("scan_deny") or []
    if not isinstance(scan_deny, list):
        raise RecipeError("scan_deny: must be a list of words ('- word' lines)")
    if len(scan_deny) > MAX_DENY_WORDS:
        raise RecipeError(f"scan_deny: at most {MAX_DENY_WORDS} words")
    for w in scan_deny:
        if not DENY_WORD.fullmatch(w) or w != w.strip():
            raise RecipeError(f"scan_deny: {w!r}: 2 to 80 characters, starting with a letter or digit (letters, digits, space, . _ @ + -)")
    settings = fm.get("settings") or {}
    if not isinstance(settings, dict):
        raise RecipeError("settings: must be 'name: value' lines (e.g. '  send_backs: 2', '  models.builder: sonnet')")
    for key, value in settings.items():
        if code_only(key):
            raise RecipeError(f"settings: {code_only(key)}")
        if not SETTING.fullmatch(key):
            raise RecipeError(f"settings: {key!r} is not a setting name (like send_backs or models.builder)")
        if not value:
            raise RecipeError(f"settings: {key} has no value")
    sections, raw_kinds, raw_stages = _sections(_lines(body))
    every_kind = _kind("Every kind", raw_kinds.pop("Every kind")).checks if "Every kind" in raw_kinds else ""  # _heading_rules
    o, used = ontology.load(), {}
    for term, word in words.items():
        check_word(o, term, word, "words", used)
    terms, rules = _conventions(sections.get("Conventions", []), o, used)
    if not raw_kinds:
        raise RecipeError(
            "the recipe has no kinds of work (add a '## Kinds of work' section with a '### <name>' kind that has a '- Checks:' line)"
        )
    return Recipe(
        text=text,
        site=fm["site"],
        version=fm["version"],
        words={**words, **terms},
        approvals=approvals,
        keeps_working=keeps,
        kinds={n: _kind(n, ls) for n, ls in raw_kinds.items()},
        extra_rules="\n".join(ln for _, ln in sections.get("Extra rules", [])).strip(),
        settings=settings,
        rules=tuple(rules),
        deny_paths=_deny(sections.get("Deny paths", [])),
        stages=_stages(o, sections, raw_stages),
        every_kind=every_kind,
        scan_deny=tuple(scan_deny),
        prepare=prepare_argv(fm["prepare"]) if "prepare" in fm else (),
    )
