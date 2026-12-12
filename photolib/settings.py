"""Settings page (P3.3, desktop only, never from a phone): the folder roles in config.json, edited from the app.

  sources        unsorted dumps: the only folders photolib proposes to organise
  handmade       your own folders: read only for proposals, deleting from them asks first
  inbox_dir      where uploads land (created if missing); files already in the old Inbox stay where they are
  auto_organise  organise dumps and new Inbox files without review

Saved with config.save() (validated, atomic, applied at once). Refused: organised/ (photolib's own) and any
.photolib-* folder as a source, hand-made folder or Inbox; a source or hand-made folder that isn't in the library.
After the sources or hand-made folders change, regroup() refreshes the proposals (group.run: no file moves).
"""
from . import config, organize, upload
from . import db as _db

FIELDS = ("sources", "handmade", "inbox_dir", "auto_organise")
OWN = organize.ORGANISED                 # "organised": photolib files into it, it is never a dump or hand-made


class SettingsError(ValueError):
    pass


def folders():
    """The folders directly inside the library folder (not hidden ones, not organised/), sorted."""
    root = _db.VOLUME / organize.LIB
    try:
        names = [p.name for p in root.iterdir() if p.is_dir()]
    except OSError:
        return []
    return sorted((n for n in names if not n.startswith(".") and n != OWN), key=str.lower)


def view():
    c = config.current()
    roles = {**{n: "source" for n in c["sources"]}, **{n: "handmade" for n in c["handmade"]},
             c["inbox_dir"]: "inbox"}
    have = folders()
    gone = [n for n in roles if n not in have and roles[n] != "inbox"]          # listed, but not there (unplugged?)
    return {"lib_dir": c["lib_dir"], **{k: c[k] for k in FIELDS},
            "folders": [{"name": n, "role": roles.get(n)} for n in have]
            + [{"name": n, "role": roles[n], "missing": True} for n in sorted(gone, key=str.lower)]}


def _bad(name):
    return name == OWN or name.startswith(".photolib")


def save(body):
    """Apply the given fields (others unchanged). Returns view() plus `regroup`: True when the sources or
    hand-made folders changed, so the page offers to refresh the proposals."""
    if not isinstance(body, dict) or set(body) - set(FIELDS):
        raise SettingsError(f"settings: only {', '.join(FIELDS)} can change here")
    c = config.current()
    new = {**c, **{k: body[k] for k in FIELDS if k in body}}
    have = set(folders())
    for k in ("sources", "handmade"):
        if not isinstance(new[k], list):
            raise SettingsError(f"{k} must be a list of folder names")
        new[k] = list(dict.fromkeys(new[k]))
        for n in new[k]:
            if not isinstance(n, str) or _bad(n):
                raise SettingsError(f"“{n}” can't be a {'source' if k == 'sources' else 'hand-made folder'}: "
                                    "photolib keeps its own files there")
            if n not in have and n not in c[k]:          # one already listed may be missing (an unplugged dump)
                raise SettingsError(f"there's no folder called “{n}” in {organize.LIB}")
    if isinstance(new["inbox_dir"], str) and _bad(new["inbox_dir"].strip()):
        raise SettingsError("the Inbox can't be organised/ or a .photolib folder")
    if new["inbox_dir"] in new["handmade"]:
        raise SettingsError("the Inbox can't also be a hand-made folder")
    new["sources"] = [s for s in new["sources"] if s != new["inbox_dir"]]   # the Inbox is always a source
    try:
        config.save(_db.ROOT, new)
    except config.ConfigError as e:                      # SystemExit subclass: never let it escape a request
        raise SettingsError(str(e).replace("photolib config: ", "")) from None
    upload.INBOX = f"{organize.LIB}/{config.INBOX_DIR}"  # bound at import; uploads land in the new one now
    upload.ensure_inbox()
    return {**view(), "regroup": new["sources"] != c["sources"] or sorted(new["handmade"]) != sorted(c["handmade"])}


def regroup(db):
    """Refresh the proposals for the dumps (group.run). Nothing moves on disk."""
    from . import group
    stats, _, _ = group.run(db)
    return {"events": stats.get("events"), "files": stats.get("files")}
