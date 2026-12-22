"""The blind comparison of finished films: fair packets, no leaked names, and an honest count."""
import json
import subprocess

import pytest

from adapters import audio
from tools import film_bench


@pytest.fixture(scope="module")
def bench(tmp_path_factory):
    root = tmp_path_factory.mktemp("bench")
    (root / "brief.txt").write_text("Two seconds that show a square move.")
    for name, colour in (("studio-one", "red"), ("studio-two", "blue")):
        subprocess.run([audio._command_binary("ffmpeg"), "-y", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d=2,drawbox=c={colour}:t=20",
                        "-f", "lavfi", "-i", "sine=440:d=2", "-pix_fmt", "yuv420p", "-metadata", f"title=made by {name}", "-shortest",
                        str(root / f"{name}.mp4")], check=True)
    pair = f"square|{root / 'brief.txt'}|studio-one={root / 'studio-one.mp4'}|studio-two={root / 'studio-two.mp4'}"
    assert film_bench.main(["prepare", "--out", str(root / "out"), "--pair", pair, "--judges", "4", "--seed", "7"]) == 0
    return root / "out", pair


def test_a_packet_holds_everything_a_judge_needs_and_nothing_that_names_a_maker(bench):
    out, _ = bench
    packet = out / "packets" / "judge-1"
    names = {p.name for p in (packet / "square").iterdir()}
    assert names == {"A.mp4", "B.mp4", "A-sheet.jpg", "B-sheet.jpg", "A-changes.jpg", "B-changes.jpg", "A-sound.png", "B-sound.png",
                     "brief.txt", "facts.json"}
    for path in packet.rglob("*"):
        if path.is_file():
            assert b"studio-" not in path.read_bytes(), path.name
    facts = json.loads((packet / "square" / "facts.json").read_text())
    assert facts["A"]["width"] == 320 and facts["A"]["seconds"] == pytest.approx(2, abs=.1) and facts["B"]["sound"]
    assert "There is no tie" in (packet / "TASK.md").read_text() and "Save my answers" in (packet / "index.html").read_text()


def test_half_of_the_judges_see_the_pair_the_other_way_round(bench):
    key = json.loads((bench[0] / "key.json").read_text())
    shown_first = [key[f"judge-{n}"]["square"]["A"] for n in range(1, 5)]
    assert sorted(shown_first) == ["studio-one", "studio-one", "studio-two", "studio-two"]


def test_a_second_deal_never_lands_on_the_first(bench):
    out, pair = bench
    with pytest.raises(SystemExit):
        film_bench.main(["prepare", "--out", str(out), "--pair", pair])
    with pytest.raises(SystemExit):
        film_bench.parse_pair("square|missing.txt|a=x.mp4|b=y.mp4")


def test_the_count_puts_the_names_back_and_says_what_it_proves(bench, capsys):
    out, _ = bench
    key = json.loads((out / "key.json").read_text())
    for judge, dealt in list(key.items())[:3]:
        won = next(label for label, name in dealt["square"].items() if name == "studio-two")
        lost = "B" if won == "A" else "A"
        (out / "answers" / f"{judge}.json").write_text(json.dumps(
            {"square": {"winner": won, "why": "clearer", won: {"idea": 5, "motion": 4, "made-up": 5}, lost: {"idea": 2, "motion": 9}}}))
    assert film_bench.main(["score", "--out", str(out)]) == 0
    said = capsys.readouterr().out
    result = json.loads((out / "result.json").read_text())
    assert result["wins"] == {"studio-one": 0, "studio-two": 3} and result["votes"] == 3
    assert result["pairs"]["square"]["scores"]["studio-two"] == {"idea": 5.0, "motion": 4.0}
    assert result["pairs"]["square"]["scores"]["studio-one"] == {"idea": 2.0}      # 9 is no score
    assert result["reads_as"] == "a direction, no proof" and "No answer from: judge-4/square" in said


def test_chance_is_told_as_it_is():
    assert film_bench.by_chance(2, 4) == 1.0
    assert film_bench.by_chance(4, 4) == film_bench.by_chance(0, 4) == .125
    assert film_bench.by_chance(9, 10) < film_bench.SURE < film_bench.by_chance(8, 10)
    assert film_bench.score({}, {})["votes"] == 0


def test_eight_judges_of_one_brief_are_one_brief():
    def told(briefs: int, judges: int) -> dict:
        key = {f"judge-{n}": {f"brief-{b}": {"A": "one", "B": "two"} for b in range(briefs)} for n in range(judges)}
        return film_bench.score(key, {judge: {b: {"winner": "A"} for b in dealt} for judge, dealt in key.items()})
    assert told(1, 8)["votes"] == 8 and told(1, 8)["reads_as"] == "a direction, no proof"
    assert told(2, 4)["briefs"] == {"one": 2, "two": 0} and told(2, 4)["chance"] == .5
    assert told(8, 2)["reads_as"] == "a result"


@pytest.mark.parametrize("name", ["../out", "/tmp/out", "a/b", "..", "", ".hidden"])
def test_a_name_that_would_leave_the_folder_is_refused(tmp_path, name):
    for made in ("brief.txt", "a.mp4", "b.mp4"):
        (tmp_path / made).write_text("x")
    films = f"b={tmp_path / 'b.mp4'}"
    for pair in (f"{name}|{tmp_path / 'brief.txt'}|a={tmp_path / 'a.mp4'}|{films}", f"ok|{tmp_path / 'brief.txt'}|{name}={tmp_path / 'a.mp4'}|{films}"):
        with pytest.raises(SystemExit):
            film_bench.parse_pair(pair)


def test_films_left_from_another_time_never_reach_a_judge(bench, tmp_path):
    (tmp_path / "films" / "square" / "studio-one").mkdir(parents=True)
    (tmp_path / "films" / "square" / "studio-one" / "notes.txt").write_text("ours")
    with pytest.raises(SystemExit):
        film_bench.main(["prepare", "--out", str(tmp_path), "--pair", bench[1]])


def test_a_score_that_nobody_gave_is_not_a_zero():
    key = {"judge-1": {"one": {"A": "x", "B": "y"}}}
    said = film_bench.report(film_bench.score(key, {"judge-1": {"one": {"winner": "A", "A": {"idea": 4}, "B": {"idea": 2}}}}))
    row = next(line for line in said.splitlines() if line.strip().startswith("motion"))
    assert "0.00" not in said and row.split()[1:] == ["-", "-"]
