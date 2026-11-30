from bs4 import BeautifulSoup

from app import library
from scripts.import_html import chapter_links, clean_chapter


def test_quarto_keeps_code_out_of_prose_and_scores():
    html='<main class="content"><h1>Mesures</h1><div><p>La dispersion.</p><pre><code>sample_magic(x)</code></pre></div></main>'
    _,reader,records=clean_chapter(html,'https://example.org/book/ch.html','quarto')
    assert 'sample_magic(x)' in reader
    assert all('sample_magic' not in r['text'] for r in records)
    soup=BeautifulSoup('<nav id="quarto-sidebar"><a class="sidebar-link" href="./ch.html">Mesures</a></nav>','html.parser')
    assert list(chapter_links(soup,'https://example.org/book/','quarto'))==['https://example.org/book/ch.html']


def test_edtechbooks_preserves_author_description():
    html='<title>Grammaire</title><div id="chapter-contents"><p><img src="word.png" alt="Nuage de verbes"></p></div>'
    _,reader,records=clean_chapter(html,'https://example.org/grammaire/verbes','edtechbooks')
    assert 'Nuage de verbes' in reader
    assert records[0]['images'][0]['alt']=='Nuage de verbes'


def test_collection_language_preference_and_manual_selection():
    index=library()
    assert index.search("Qu’est-ce qu’un écart-type ?",limit=1)[0]['doc']=='methodes-quantitatives'
    assert index.search('What is a standard deviation?',limit=1)[0]['doc']=='openintro-statistics-4e'
    assert index.search('Qu’est-ce que le subjonctif ?',limit=1)[0]['doc']=='grammaire-ouverte'
    assert index.search('écart-type','openintro-statistics-4e',1)[0]['doc']=='openintro-statistics-4e'
    assert index.search('Qu’est-ce qu’un thesis statement ?',limit=1)[0]['doc']=='writing-for-success-html'


def test_cached_alt_and_caption_fallback_without_model(monkeypatch):
    from types import SimpleNamespace
    from scripts.import_html import complete_image_alts
    from unittest.mock import Mock

    soup=BeautifulSoup('<figure><img alt="image"><figcaption>Distribution des notes</figcaption></figure><img><img>', 'html.parser')
    images=soup.select('img')
    metadata={id(img):{'alt':img.get('alt',''),'source_url':str(i)} for i,img in enumerate(images)}
    media=SimpleNamespace(records={'0':{'status':'ok'},'1':{'status':'ok'},
                                   '2':{'status':'ok','alt_source':'ai','alt_fr':'En cache','alt_en':'Cached'}})
    monkeypatch.setattr('scripts.import_pdf_figures.describe',Mock(side_effect=AssertionError('unexpected model call')))
    complete_image_alts(soup,media,metadata,'Mesures',False)
    assert [img['alt'] for img in images]==['Distribution des notes','Figure from Mesures','En cache']
    assert [metadata[id(img)]['alt_source'] for img in images]==['caption','caption','ai']
