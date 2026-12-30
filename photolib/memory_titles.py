"""Display titles from confirmed people in the actual selection. No changes to stored names."""
from collections import Counter, defaultdict

from .organize import VISIBLE

_LABEL = {"Mother": "Mom", "Father": "Dad", "Brother": "your brother", "Sister": "your sister",
          "Child": "your child", "Partner": "your partner", "Grandparent": "your grandparent"}
_PARENT = {"Mother", "Father"}


class Titles:
    def __init__(self, db, relations):
        self.names = {}
        self.roles = {}
        self.faces = defaultdict(set)
        for pid, name, role, h in db.execute(f"""
            SELECT p.id, p.name, p.relation, m.content_hash
            FROM person p JOIN face f ON f.person_id = p.id JOIN media m ON m.id = f.media_id
            WHERE p.auto = 0 AND p.hidden = 0 AND coalesce(p.mute_memories,0) = 0
              AND coalesce(f.source,'') <> 'rejected' AND m.content_hash IS NOT NULL
              AND {VISIBLE.replace('rel_path', 'm.rel_path')}"""):
            if not name.strip():
                continue
            self.names[pid] = name
            self.roles[pid] = role if relations else None
            self.faces[h].add(pid)

    def _label(self, pid):
        return _LABEL.get(self.roles[pid], self.names[pid].split()[0])

    def title(self, hashes, *, years=False, subjects=()):
        """Use people present in at least half the photos. A pair must appear together."""
        groups = [self.faces.get(h, ()) for h in hashes]
        counts = Counter(pid for group in groups for pid in group)
        if not counts:
            return None
        threshold = (len(groups) + 1) // 2
        generations = 0
        for group in groups:
            roles = {self.roles[pid] for pid in group}
            if "Me" in roles and roles & _PARENT and roles & {"Grandparent", "Child"}:
                generations += 1
        if generations >= threshold:
            return "Three generations together"

        candidates = sorted((pid for pid in (subjects or counts) if counts[pid] >= threshold),
                            key=lambda pid: (-counts[pid], pid))
        if not candidates:
            return None
        a = candidates[0]
        b = next((pid for pid in candidates[1:] if sum(a in g and pid in g for g in groups) >= threshold), None)
        if b is None:
            if self.roles[a] == "Me":
                return "You through the years" if years else None
            return "With " + self._label(a)
        if self.roles[b] == "Me" or (self.roles[b] == "Mother" and self.roles[a] == "Father"):
            a, b = b, a
        if self.roles[a] == "Me":
            return "You and " + self._label(b) + (" through the years" if years else "")
        left, right = self._label(a), self._label(b)
        if left == right:
            left, right = self.names[a], self.names[b]
        joiner = " and " if self.roles[a] in _LABEL or self.roles[b] in _LABEL else " & "
        return "With " + left + joiner + right

    def story(self, story, slides, subjects, multiple_years):
        """Decorate a response copy only. Shared cached plans contain no relationship labels."""
        if story["kind"] not in ("person", "together", "trip", "on_this_day"):
            return
        years = story["kind"] == "together" and multiple_years
        title = self.title(slides["h"], years=years, subjects=subjects)
        if not title or title == story["title"]:
            return
        # Albums can be seen by guests. Suggest the original, relationship-free name.
        story["album_name"] = " · ".join(filter(None, (story["title"], story["subtitle"])))
        if story["kind"] in ("on_this_day", "trip"):
            story["subtitle"] = story["title"] + " · " + story["subtitle"]
        story["title"] = title
