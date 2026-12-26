"""What changed between two versions, from their parts lists."""
import model_versions

HEADER = "Part Name,Color,Quantity,Part ID,Color Code\n"


def bom(path, rows):
    path.write_text(HEADER + "".join(f'"{n}","{c}",{q},{p}.dat,0\n' for n, c, q, p in rows))


def test_bom_diff_recoloured_added_removed_and_count(tmp_path):
    a, b = tmp_path / "a.mpd", tmp_path / "b.mpd"
    bom(a.with_suffix(".csv"), [("Brick 2 x 4", "Red", 4, "3001"), ("Plate 1 x 2", "White", 2, "3023"),
                                ("Tile 1 x 1", "Black", 3, "3070b")])
    bom(b.with_suffix(".csv"), [("Brick 2 x 4", "Red", 1, "3001"), ("Brick 2 x 4", "Blue", 3, "3001"),
                                ("Plate 1 x 2", "White", 2, "3023"), ("Slope 45 2 x 2", "Red", 2, "3039")])
    d = model_versions.diff(a, b)
    assert d["delta"] == 0 + 2 - 3 and d["total"] == 8
    assert d["recoloured"] == [{"part": "3001", "name": "Brick 2 x 4", "from": "Red", "to": "Blue", "qty": 3}]
    assert [(i["part"], i["qty"]) for i in d["added"]] == [("3039", 2)]
    assert [(i["part"], i["qty"]) for i in d["removed"]] == [("3070b", 3)]
    assert d["summary"].startswith("-1 part (8 total)")
    assert "recoloured 3 x Brick 2 x 4 Red to Blue" in d["summary"]


def test_bom_diff_without_changes_or_boms(tmp_path):
    a, b = tmp_path / "a.mpd", tmp_path / "b.mpd"
    assert model_versions.diff(a, b) is None
    bom(a.with_suffix(".csv"), [("Brick", "Red", 2, "3001")])
    bom(b.with_suffix(".csv"), [("Brick", "Red", 2, "3001")])
    assert model_versions.diff(a, b)["summary"] == "No part changes"
