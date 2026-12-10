"""The names kankan gives its lists: the ``list_prefix`` setting joined to the list's name by one space."""
from types import SimpleNamespace

from kankan import listnames
from kankan.trello import TList


def test_title():
    assert listnames.title("impl", "kk:") == "kk: Implementation"
    assert listnames.title("impl", "") == "Implementation"


def test_adoption_names():
    assert listnames.adoption_names("kankan", "ai:", "kk:") == ("ai: kankan", "kk: kankan", "kankan")
    assert listnames.adoption_names("kankan", "kk:", "kk:") == ("kk: kankan", "kankan")
    assert listnames.adoption_names("kankan", "", "") == ("kankan",)


def _board(**names):
    """A configuration whose lists are ``names`` (key → name) and a snapshot that holds them and a user's list."""
    lists = {key: TList(f"id-{key}", name, False, float(index)) for index, (key, name) in enumerate(names.items())}
    lists["ideas"] = TList("id-ideas", "kk: Ideas", False, 99.0)  # not kankan's
    cfg = SimpleNamespace(lists={key: lst.id for key, lst in lists.items() if key != "ideas"})
    return cfg, SimpleNamespace(lists={lst.id: lst for lst in lists.values()})


def test_renames_replace_the_old_prefix_keeping_the_rest():
    cfg, snap = _board(analysis="kk: Analysis", review="kk: Revisione", done="Done")
    assert listnames.renames(cfg, snap, "kk:", "ai:") == [("id-analysis", "ai: Analysis"),
                                                          ("id-review", "ai: Revisione")]
    assert listnames.renames(cfg, snap, "kk:", "") == [("id-analysis", "Analysis"), ("id-review", "Revisione")]
    assert listnames.renames(cfg, snap, "kk:", "kk:") == []


def test_renames_from_no_prefix_prefix_every_kankan_list_once():
    cfg, snap = _board(analysis="Analysis", review="Revisione", done="kk: Done")
    assert listnames.renames(cfg, snap, "", "kk:") == [("id-analysis", "kk: Analysis"), ("id-review", "kk: Revisione")]


def test_renames_skip_archived_and_missing_lists():
    cfg, snap = _board(analysis="kk: Analysis", review="kk: Review")
    snap.lists["id-review"].closed = True
    cfg.lists["done"] = "id-gone"
    assert listnames.renames(cfg, snap, "kk:", "ai:") == [("id-analysis", "ai: Analysis")]
