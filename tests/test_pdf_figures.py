import re
from unittest.mock import Mock
import fitz
import pytest
from pdf_figures import CAPTION, clean
from scripts.import_pdf_figures import alternatives, region


@pytest.mark.parametrize(
    "caption",
    ["Figure 3.2: axes", "Figure 3.2 : axes", "Fig. 3.2 Graph", "Figure 3.2 – axes"],
)
def test_caption(caption):
    assert re.match(CAPTION, caption, re.I)[1] == "3.2"


def test_crop_and_empty_page():
    doc = fitz.open()
    page = doc.new_page()
    cap = fitz.Rect(50, 170, 250, 190)
    assert region(page, cap, [], [])[1] == "page"
    page.draw_rect(fitz.Rect(60, 70, 230, 150))
    box, kind = region(page, cap, [], [])
    assert (
        kind == "figure"
        and box.contains(fitz.Rect(60, 70, 230, 150))
        and box.y1 < cap.y0
    )


def test_description_sources(caplog):
    model = Mock(return_value=("English", "Français"))
    assert alternatives("page", 5, "Figure", model) == (
        "Figure (page 5)",
        "Figure (page 5)",
        "caption",
    )
    model.assert_not_called()
    assert alternatives("figure", 5, "Figure", model) == ("English", "Français", "ai")
    model.side_effect = ValueError()
    assert alternatives("figure", 5, "Figure", model) == ("Figure", "Figure", "caption")
    assert "ValueError" in caplog.text


def test_french_text():
    assert clean("diﬀé-\nrentiel ﬁ ﬂ é θ ≥ −") == "différentiel fi fl é θ ≥ −"


def test_reader_figure_highlight_and_preview_privacy():
    from app import create_app, library

    doc = "openintro-statistics-4e"
    fig = library().pdf_figures[doc]["1.8"]
    client = create_app({"TESTING": True}).test_client()
    data = client.get(
        f"/api/reader/{doc}/16", query_string={"ids": fig["target_id"], "figure": "1.8"}
    ).json
    assert data["boxes"] == [fig["bbox"]]
    assert data["selected_ids"] == [fig["target_id"]]
    assert client.get(f"/pdf-figures/{doc}/preview.html").status_code == 404


def test_reimport_reuses_bilingual_description(tmp_path, monkeypatch):
    import json
    from argparse import Namespace
    from scripts import import_pdf_figures as importer

    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps({"documents": [{"id": "sample", "file": "sample.pdf"}]})
    )
    with fitz.open() as pdf:
        page = pdf.new_page()
        page.draw_rect(fitz.Rect(70, 90, 190, 180))
        page.insert_text((70, 205), "Fig. 3.2: Example chart")
        pdf.save(tmp_path / "sample.pdf")
    model = Mock(return_value=("A square.", "Un carré."))
    monkeypatch.setattr(importer, "describe", model)
    args = Namespace(
        id="sample", manifest=manifest, caption_regex=None, refresh=False, offline=False
    )
    importer.run(args)
    importer.run(args)
    model.assert_called_once()
    args.refresh = True
    importer.run(args)
    assert model.call_count == 2
    (row,) = json.loads((tmp_path / "sample-figures/figures.json").read_text())
    assert (row["alt_fr"], row["alt_source"], row["crop"]) == (
        "Un carré.",
        "ai",
        "figure",
    )


def test_named_french_figure_prefers_french_book_without_planning(monkeypatch):
    import app

    monkeypatch.setattr(
        app.ai, "plan", Mock(side_effect=AssertionError("unexpected plan"))
    )
    client = app.create_app({"TESTING": True}).test_client()
    with client.session_transaction() as session:
        session["csrf"] = "named"
    data = client.post(
        "/api/ask",
        json={"question": "Montrez la figure 2.1."},
        headers={"X-CSRF-Token": "named"},
    ).json
    (fig,) = data["figures"]
    assert fig["local_url"] == "/pdf-figures/dionne-calcul-2023/figure-2.1.png"
    assert (
        fig["alt"] == app.library().pdf_figures["dionne-calcul-2023"]["2.1"]["alt_fr"]
    )


def test_named_figure_without_import_uses_verified_page():
    from types import SimpleNamespace
    from app import create_app, named_pdf_figure

    entry = {"id": "uncropped", "format": "pdf", "language": "fr-CA", "title": "Essai"}
    block = {"doc": "uncropped", "page": 9, "id": "p1", "text": "Figure 3.2 – Exemple"}
    index = SimpleNamespace(pdf_figures={}, pages={("uncropped", 9): [block]})
    with create_app().app_context():
        data = named_pdf_figure(index, [entry], "3.2", "fr-CA", "fr-CA").json
    assert data["figures"] == [] and "page 9" in data["book_answer"]


def test_embedded_math_font_and_exponents():
    from app import BASE
    from pdf_figures import blocks_for
    import json

    entry = next(
        e
        for e in json.loads((BASE / "content/manifest.json").read_text())["documents"]
        if e["id"] == "dionne-calcul-2023"
    )
    with fitz.open(BASE / "content" / entry["file"]) as doc:
        text = lambda n: " ".join(
            b["text"]
            for b in blocks_for(doc[n - 1], entry["id"], entry["pdf_glyph_labels"])
        )
        assert "S_(0)10^(αt)" in text(65)
        assert "∑" in text(101) and "�" not in text(101)


def test_reader_replaces_figure_ticks_in_page_and_highlight_reading_order():
    from app import library
    from reader_backend import page_data

    index = library()
    doc = "openintro-statistics-4e"
    figure = index.pdf_figures[doc]["2.7"]
    page = page_data(index, doc, 46, ids=["p4", figure["target_id"]])
    spoken = "Figure 2.7. AI-generated description. " + figure["alt_en"]
    ids = [b["id"] for b in page["blocks"]]
    assert ids[ids.index("p3")+1:ids.index("p23")] == [figure["target_id"]]
    assert page["text"].count(spoken) == 1
    assert page["passage_texts"] == [spoken]
