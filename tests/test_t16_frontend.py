"""TASKS T16: input front end. Tests drive the Flask app and check what it writes with independent readers
(openpyxl, yaml, the context builder, the rendered docx), never the front end's own view of it."""
from __future__ import annotations

import hashlib
import io
import json
import shutil
import sys
import uuid
import zipfile
from pathlib import Path

import openpyxl
import pytest
import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import build_report as br  # noqa: E402
from src import figure_slots as fs  # noqa: E402
from src import project_config as pc  # noqa: E402
from src.context_builder import ContextBuilder  # noqa: E402
from src.frontend import model as m  # noqa: E402
from src.frontend.app import create_app  # noqa: E402
from src.frontend.runner import Runner, command  # noqa: E402
from src.input_workbook import InputWorkbook, load_definition  # noqa: E402

DEF = yaml.safe_load((ROOT / "config" / "workbook_inputs.yaml").read_text(encoding="utf-8"))
SHEETS = DEF["sheets"]
PL = "foundation.property_line_columns"


def sheet_id(name: str) -> int:
    return [s["name"] for s in SHEETS].index(name)


def png(w: int = 400, h: int = 300) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (w, h), (30, 90, 160)).save(b, "PNG")
    return b.getvalue()


def cell(path: Path, sheet: str, key: str):
    """Column C of the row whose column A is key (independent of the code under test)."""
    ws = openpyxl.load_workbook(path)[sheet[:31]]
    for r in range(2, ws.max_row + 1):
        if ws.cell(r, 1).value == key:
            return ws.cell(r, 3).value
    raise KeyError(key)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def app():
    a = create_app()
    a.config["TESTING"] = True
    return a


@pytest.fixture()
def client(app):
    return app.test_client()


@pytest.fixture()
def tok(app):
    return app.config["TOKEN"]


@pytest.fixture()
def proj(client, tok):
    """A new project created through the front end, with copies of the re-extracted sample tables and the sample
    workbook (removed afterwards)."""
    name = f"t16_{uuid.uuid4().hex[:8]}"
    r = client.post("/new", data={"_token": tok, "name": name})
    assert r.status_code == 302
    folder = pc.PROJECTS / name
    for sub in ("tables", "sls_tables"):
        shutil.rmtree(folder / sub)
        shutil.copytree(pc.PROJECTS / "sample_reextract" / sub, folder / sub)
    shutil.copy(ROOT / "inputs" / "Project_Input.xlsx", folder / "Project_Input.xlsx")
    yield name
    shutil.rmtree(folder, ignore_errors=True)
    shutil.rmtree(ROOT / "build" / name, ignore_errors=True)


# ------------------------------------------------------------------------------------------- coverage
def test_every_workbook_input_is_on_a_form(client):
    """Each field of config/workbook_inputs.yaml has an input on its sheet page; each table its columns."""
    for i, sheet in enumerate(SHEETS):
        html = client.get(f"/p/sample/inputs/{i}").get_data(as_text=True)
        if "fields" in sheet:
            for f in sheet["fields"]:
                assert f'name="f:{f["key"]}"' in html, f["key"]
                if f.get("type") == "choice":
                    for c in f["choices"]:
                        assert f">{c}</option>" in html
        else:
            for ci, col in enumerate(sheet["rows"]["columns"]):
                assert f'name="r:{sheet["rows"]["key"]}:0:{ci}"' in html
                assert col["name"] in html


def test_every_user_image_slot_is_listed(client):
    html = client.get("/p/sample/images").get_data(as_text=True)
    cfg = yaml.safe_load((ROOT / "config" / "figure_slots.yaml").read_text(encoding="utf-8"))
    keys = [s["key"] for s in cfg["slots"] if s["action"] == "user"]
    assert keys and all(f'id="{k}"' in html for k in keys)


def test_settings_page_covers_config_yaml(client, proj):
    """Every key the project loader requires has a settings input (no setting is left to hand-editing)."""
    html = client.get(f"/p/{proj}/settings").get_data(as_text=True)
    for name, *_ in m.SETTINGS:
        assert f'name="{name}"' in html
    required = {"cases.uls.X": "uls_x", "cases.uls.Y": "uls_y", "cases.sls.X": "sls_x", "cases.sls.Y": "sls_y",
                "factors.rmu": "rmu", "factors.omega_u": "omega_u", "factors.omega_s": "omega_s",
                "cases.base_reaction_extra": "base_reaction_extra",
                "cases.reaction_combo_keywords": "reaction_combo_keywords"}
    assert set(pc.REQUIRED) - {"project", "units"} <= set(required)
    assert set(required.values()) <= {name for name, *_ in m.SETTINGS}


# ------------------------------------------------------------------------------------------- workbook
def test_valid_values_are_written_typed(client, tok, proj):
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    r = client.post(f"/p/{proj}/inputs/{sheet_id('Foundation')}",
                    data={"_token": tok, "f:foundation.sbc_kn_m2": "135", "f:foundation.sbc_increase_eq_pct": "50"})
    assert r.status_code == 302
    assert cell(wb, "Foundation", "foundation.sbc_kn_m2") == 135
    assert cell(wb, "Foundation", "foundation.sbc_increase_eq_pct") == 50
    data, _ = InputWorkbook().read(wb)
    assert data["foundation"]["sbc_kn_m2"] == 135


def test_invalid_value_writes_nothing(client, tok, proj):
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    before = digest(wb)
    r = client.post(f"/p/{proj}/inputs/{sheet_id('Foundation')}",
                    data={"_token": tok, "f:foundation.sbc_kn_m2": "12o", "f:foundation.clear_cover_mm": "40"})
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "nothing saved" in html and "invalid number value" in html
    assert digest(wb) == before                       # the valid entry of the same post is not written either


def test_choice_outside_the_list_is_refused(client, tok, proj):
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    before = digest(wb)
    r = client.post(f"/p/{proj}/inputs/{sheet_id('Site & Soil')}", data={"_token": tok, "f:seismic.soil_class": "E"})
    assert "allowed A, B, C, D" in r.get_data(as_text=True)
    assert digest(wb) == before


def test_cleared_required_value_stays_empty(client, tok, proj):
    """No default is filled in: a cleared required value is empty in the workbook and reported as missing."""
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    r = client.post(f"/p/{proj}/inputs/{sheet_id('Site & Soil')}",
                    data={"_token": tok, "f:seismic.zone_factor_z": ""})
    assert r.status_code == 302
    assert cell(wb, "Site & Soil", "seismic.zone_factor_z") is None
    _, problems = InputWorkbook().read(wb)
    assert {"sheet": "Site & Soil", "key": "seismic.zone_factor_z", "reason": "empty"}.items() <= \
        next(p for p in problems if p["key"] == "seismic.zone_factor_z").items()
    assert "seismic.zone_factor_z" in client.get(f"/p/{proj}").get_data(as_text=True)


def test_property_line_rows(client, tok, proj):
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    url = f"/p/{proj}/inputs/{sheet_id('Property Line')}"
    row = lambda i, *v: {f"r:{PL}:{i}:{c}": x for c, x in enumerate(v)}  # noqa: E731
    before = digest(wb)
    html = client.post(url, data={"_token": tok, **row(0, "99", "X-", "0")}).get_data(as_text=True)
    assert "base joint &#39;99&#39; has no column in the model" in html or "base joint '99' has no column" in html
    html = client.post(url, data={"_token": tok, **row(0, "1", "X-", "")}).get_data(as_text=True)
    assert "is empty" in html
    html = client.post(url, data={"_token": tok, **row(0, "1", "Z+", "0")}).get_data(as_text=True)
    assert "invalid value" in html
    assert digest(wb) == before
    r = client.post(url, data={"_token": tok, **row(0, "1", "X-", "0"), **row(1, "", "", ""), **row(2, "5", "Y-", "25")})
    assert r.status_code == 302
    ws = openpyxl.load_workbook(wb)["Property Line"]
    assert [[ws.cell(r, c).value for c in (1, 2, 3)] for r in (2, 3, 4)] == [["1", "X-", 0], ["5", "Y-", 25], [None] * 3]
    # the plan shows the model's base columns
    html = client.get(url).get_data(as_text=True)
    cols = json.loads(html.split("drawPlan(", 1)[1].split(", [", 1)[0])
    assert sorted(c["label"] for c in cols) == [str(i) for i in range(1, 9)]


def test_property_line_rows_reach_the_footing_design(client, tok, proj):
    """A property-line column entered in the front end gets the combined and strap options in the context."""
    url = f"/p/{proj}/inputs/{sheet_id('Property Line')}"
    assert client.post(url, data={"_token": tok, f"r:{PL}:0:0": "1", f"r:{PL}:0:1": "X-",
                                  f"r:{PL}:0:2": "0"}).status_code == 302
    assert client.post(f"/p/{proj}/inputs/{sheet_id('Foundation')}",
                       data={"_token": tok, "f:foundation.sbc_increase_eq_pct": "50"}).status_code == 302
    folder = pc.PROJECTS / proj
    e2k = next((folder / "tables").glob("*.e2k"))
    ctx = ContextBuilder().build(folder / "tables", folder / "sls_tables", e2k, folder / "Project_Input.xlsx",
                                 ROOT / "build" / proj / "ctx")
    rows = ctx["table"]["foundation"]["property_line"]["rows"]
    options = {r["option"] for r in rows if str(r["column"]).startswith("1 (X-)")}
    assert {"combined"} < options and len(options) >= 2, rows       # combined and strap-beam designs


def test_beam_label_checked_against_model(client, tok, proj):
    url = f"/p/{proj}/inputs/{sheet_id('Beam Supports')}"
    k = "design.beam_support_overrides"
    html = client.post(url, data={"_token": tok, f"r:{k}:0:0": "Story1", f"r:{k}:0:1": "B999",
                                  f"r:{k}:0:2": "Continuous"}).get_data(as_text=True)
    assert "is not in the model" in html
    import csv
    with (pc.PROJECTS / proj / "tables" / "17_Frame_Assignments.csv").open(encoding="utf-8-sig") as f:
        beam = next(r for r in csv.DictReader(f) if r["Type"] == "Beam")
    r = client.post(url, data={"_token": tok, f"r:{k}:0:0": beam["Story"], f"r:{k}:0:1": beam["Label"],
                               f"r:{k}:0:2": "Continuous"})
    assert r.status_code == 302


# ------------------------------------------------------------------------------------------- guards
def test_sample_is_read_only(client, tok):
    wb = ROOT / "inputs" / "Project_Input.xlsx"
    before = digest(wb)
    r = client.post(f"/p/sample/inputs/{sheet_id('Foundation')}",
                    data={"_token": tok, "f:foundation.sbc_kn_m2": "999"}, follow_redirects=True)
    assert "read-only" in r.get_data(as_text=True)
    r = client.post("/p/sample/images/figure.project.cover",
                    data={"_token": tok, "file": (io.BytesIO(png()), "a.png")}, content_type="multipart/form-data")
    assert digest(wb) == before and not (ROOT / "inputs" / "images").exists()
    r = client.post("/p/sample/run/extract", data={"_token": tok}, follow_redirects=True)
    assert "never re-extracted" in r.get_data(as_text=True)


def test_post_needs_the_session_token(client, tok, proj):
    wb = pc.PROJECTS / proj / "Project_Input.xlsx"
    before = digest(wb)
    assert client.post(f"/p/{proj}/inputs/0", data={"f:project.report_title": "x"}).status_code == 403
    assert client.post(f"/p/{proj}/inputs/0", data={"_token": "wrong", "f:project.report_title": "x"}).status_code == 403
    assert client.post(f"/p/{proj}/run/inputs", data={}).status_code == 403
    assert digest(wb) == before


def test_outputs_are_whitelisted(client, proj):
    assert client.get(f"/p/{proj}/out/..%2F..%2Fconfig.yaml").status_code in (302, 404)
    assert client.get(f"/p/{proj}/out/pdf").status_code == 404          # not built yet
    assert client.get("/p/..%2Fconfig/settings").status_code == 404


# ------------------------------------------------------------------------------------------- settings
def test_settings_round_trip(client, tok, proj):
    form = {"_token": tok, "uls_x": "EQX-ULS", "uls_y": "EQY-ULS", "sls_x": "EQX-SLS", "sls_y": "EQY-SLS",
            "base_reaction_extra": "Dead, Live", "reaction_combo_keywords": "DL + LL, ENV-ULS",
            "rmu": "4", "omega_u": "1.5", "omega_s": "1.25", "apply_kd": "on", "uls_e2k": "", "building_separation": ""}
    html = client.post(f"/p/{proj}/settings", data=form, follow_redirects=True).get_data(as_text=True)
    assert "Settings saved." in html and "Still needed" not in html
    data = yaml.safe_load((pc.PROJECTS / proj / "config.yaml").read_text(encoding="utf-8"))
    assert data["cases"] == {"uls": {"X": "EQX-ULS", "Y": "EQY-ULS"}, "sls": {"X": "EQX-SLS", "Y": "EQY-SLS"},
                             "base_reaction_extra": ["Dead", "Live"], "reaction_combo_keywords": ["DL + LL", "ENV-ULS"]}
    assert data["factors"] == {"rmu": 4, "omega_u": 1.5, "omega_s": 1.25}
    assert data["options"] == {"apply_kd": True, "building_separation": None}
    assert pc.load(proj).rmu == 4


def test_settings_refuse_bad_numbers_and_report_gaps(client, tok, proj):
    before = digest(pc.PROJECTS / proj / "config.yaml")
    html = client.post(f"/p/{proj}/settings", data={"_token": tok, "rmu": "four", "omega_u": "-1"}).get_data(as_text=True)
    assert "is not a number" in html and "positive number" in html
    assert digest(pc.PROJECTS / proj / "config.yaml") == before
    html = client.post(f"/p/{proj}/settings", data={"_token": tok, "rmu": "4"},
                       follow_redirects=True).get_data(as_text=True)
    assert "Still needed" in html and "is empty" in html          # nothing defaulted


# ------------------------------------------------------------------------------------------- images
def test_image_upload_reaches_the_report(client, tok, proj, tmp_path):
    key = "figure.building.plan_of_building"
    r = client.post(f"/p/{proj}/images/{key}", data={"_token": tok, "file": (io.BytesIO(png(800, 200)), "Plan.PNG")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    f = pc.PROJECTS / proj / "images" / f"{key}.png"
    assert f.is_file() and Image.open(f).size == (800, 200)
    folder = pc.PROJECTS / proj
    e2k = next((folder / "tables").glob("*.e2k"))
    ctx = ContextBuilder().build(folder / "tables", folder / "sls_tables", e2k, folder / "Project_Input.xlsx",
                                 tmp_path / "ctx")
    assert ctx["figure"]["building"]["plan_of_building"] == {"path": f"projects/{proj}/images/{key}.png"}
    assert ctx["figure"]["building"]["section_of_building"].startswith("[[MISSING:")
    docx = tmp_path / "r.docx"
    br.render(br.lenient_context(ctx), docx)
    box = br.image_slot_boxes()[key]
    with zipfile.ZipFile(docx) as z:
        xml = z.read("word/document.xml").decode("utf-8")
        media = [z.read(n) for n in z.namelist() if n.startswith("word/media/")]
    assert f.read_bytes() in media
    import re
    exts = [(int(a), int(b)) for a, b in re.findall(r'<wp:extent cx="(\d+)" cy="(\d+)"', xml)]
    # the user image: fills the box width (800x200 is wider than the box), keeps 4:1
    want = (box["width_emu"], box["width_emu"] // 4)
    assert any(abs(cx - want[0]) <= 2 and abs(cy - want[1]) <= 2 for cx, cy in exts)
    assert f"[[MISSING: {key}" not in xml and "{{" not in xml
    # mutation: remove it -> the slot is MISSING again
    assert client.post(f"/p/{proj}/images/{key}", data={"_token": tok, "delete": "1"}).status_code == 302
    ctx = ContextBuilder().build(folder / "tables", folder / "sls_tables", e2k, folder / "Project_Input.xlsx",
                                 tmp_path / "ctx2")
    assert ctx["figure"]["building"]["plan_of_building"] == f"[[MISSING: {key}]]"


def test_bad_images_are_refused(client, tok, proj):
    key = "figure.project.cover"
    d = pc.PROJECTS / proj / "images"
    html = client.post(f"/p/{proj}/images/{key}", data={"_token": tok, "file": (io.BytesIO(b"GIF89a..."), "x.png")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "not a readable image" in html
    b = io.BytesIO()
    Image.new("RGB", (10, 10)).save(b, "GIF")
    html = client.post(f"/p/{proj}/images/{key}", data={"_token": tok, "file": (io.BytesIO(b.getvalue()), "x.gif")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "only .png, .jpg, .jpeg" in html
    html = client.post(f"/p/{proj}/images/table.foundation.pads", data={"_token": tok, "file": (io.BytesIO(png()), "a.png")},
                       content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "is not a user image slot" in html
    assert not d.exists() or not any(d.iterdir())


def test_two_files_for_one_slot_are_refused(tmp_path):
    (tmp_path / "figure.project.cover.png").write_bytes(png())
    (tmp_path / "figure.project.cover.jpg").write_bytes(png())
    with pytest.raises(fs.ImageFileError, match="two image files"):
        fs.find_user_image(tmp_path, "figure.project.cover")


def test_fit_box_keeps_aspect_and_stays_inside():
    box = {"width_emu": 6000, "height_emu": 3000}
    assert br.fit_box((100, 100), box) == (3000, 3000)
    assert br.fit_box((400, 100), box) == (6000, 1500)
    for px in [(1, 1000), (1000, 1), (333, 777)]:
        w, h = br.fit_box(px, box)
        assert w <= 6000 and h <= 3000 and (w == 6000 or h == 3000)
        assert abs(w / h - px[0] / px[1]) / (px[0] / px[1]) < 0.01


def test_image_slot_boxes_match_the_user_slots():
    cfg = yaml.safe_load((ROOT / "config" / "figure_slots.yaml").read_text(encoding="utf-8"))
    keys = {s["key"] for s in cfg["slots"] if s["action"] == "user"}
    boxes = br.image_slot_boxes()
    assert set(boxes) == keys
    assert all(b["width_emu"] > 0 and b["height_emu"] > 0 for b in boxes.values())


# ------------------------------------------------------------------------------------------- run
def test_runner_runs_main_step(proj):
    cmd = command("inputs", proj)
    assert cmd[1:] == [str(ROOT / "main.py"), "inputs", "--project", proj]
    with pytest.raises(ValueError):
        command("rm", proj)
    runner = Runner()
    runner.start("inputs", proj)
    with pytest.raises(RuntimeError, match="still running"):
        runner.start("inputs", proj)
    job = runner.wait(300)
    assert job.returncode == 0, job.lines
    assert "[OK] inputs" in "".join(job.lines)
    assert (ROOT / "build" / proj / "frontend_last_run.log").is_file()


def test_exe_launcher_finds_the_repository():
    sys.path.insert(0, str(ROOT / "tools"))
    import exe_launcher
    assert exe_launcher.repo_root() == ROOT


def test_definition_unchanged_by_front_end():
    """The front end reads the workbook definition; it never adds inputs of its own."""
    assert load_definition() == DEF
