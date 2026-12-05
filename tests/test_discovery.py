import pytest

from backend.services import discovery


def test_build_query_filters_and_rejects_unknown_label():
    q = discovery.build_query("good first issue", "Python", None)
    assert 'label:"good first issue"' in q and "no:assignee" in q and "language:Python" in q
    with pytest.raises(discovery.DiscoveryError):
        discovery.build_query('x" OR label:"y', None, None)


def test_group_by_repo():
    items = [
        {"repository_url": "https://api.github.com/repos/a/b", "number": 1, "title": "t1", "html_url": "u1", "labels": []},
        {"repository_url": "https://api.github.com/repos/a/b", "number": 2, "title": "t2", "html_url": "u2", "labels": [{"name": "gfi"}]},
        {"repository_url": "https://api.github.com/repos/c/d", "number": 3, "title": "t3", "html_url": "u3", "labels": []},
    ]
    g = discovery._group_by_repo(items)
    assert list(g) == ["a/b", "c/d"] and [i["number"] for i in g["a/b"]] == [1, 2]
    assert g["a/b"][1]["labels"] == ["gfi"]


def test_repo_infos_batches_under_query_limit(monkeypatch):
    calls = []

    def fake_get(_client, path, params=None):
        calls.append(params["q"])
        assert len(params["q"]) <= discovery.SEARCH_QUERY_MAX
        return {"items": [{"full_name": tok[5:]} for tok in params["q"].split()]}

    monkeypatch.setattr(discovery, "_get", fake_get)
    names = [f"owner{i:02d}/some-repository-name" for i in range(20)]
    infos = discovery._repo_infos(None, names)
    assert len(infos) == 20 and 1 < len(calls) < 20
