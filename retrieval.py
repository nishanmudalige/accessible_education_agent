"""Local multi-document BM25 retrieval with stable PDF-block evidence IDs.

No embeddings, database, cloud upload or API call is needed to build this index.
The exact same blocks drive search results, reader text and image overlays.
"""
from __future__ import annotations
from collections import Counter, defaultdict
from pathlib import Path
import json
import math
import re
import unicodedata
import time
from timing import emit
from planning import is_english, FRENCH
from html_books import load_html_book
import fitz
import gzip
import hashlib
from contextlib import ExitStack
from pdf_figures import REFERENCE, blocks_for

STOP = set('the a an and or of to in is are it this that how what why explain please book page le la les un une des de du et ou est sont en dans que qui comment pourquoi expliquer livre je me vous mon my for with from on au aux pour avec ce ces il elle qu does'.split())
GLOSSARY = {
    'intervalle de confiance': 'confidence interval', 'écart type': 'standard deviation',
    'écart-type': 'standard deviation', 'moyenne': 'mean average', 'médiane': 'median',
    'échantillon': 'sample sampling', 'échantillonnage': 'sampling',
    'probabilité': 'probability', 'probabilités': 'probability',
    'régression': 'regression', 'corrélation': 'correlation',
    'hypothèse': 'hypothesis testing', 'valeur p': 'p value hypothesis test',
    'loi normale': 'normal distribution', 'loi binomiale': 'binomial distribution',
    'loi de poisson': 'poisson distribution', 'variance': 'variance',
    'puissance': 'power', 'biais': 'bias', 'résidus': 'residuals',
    'données': 'data', 'écarts': 'deviations', 'indépendance': 'independence',
}

def normalize(text):
    text = text.replace('\u00ad', '')
    text = re.sub(r'(?<=\w)-\n(?=\w)', '', text)
    return re.sub(r'\s+', ' ', text).strip()

def tokens(text):
    text = ''.join(c for c in unicodedata.normalize('NFKD', text.lower()) if not unicodedata.combining(c))
    return [x for x in re.findall(r"[a-z0-9]+", text) if len(x) > 1 and x not in STOP]

def expand(query):
    return ' '.join(v for k, v in GLOSSARY.items() if k in query.lower())

def manifest_documents(manifest, seen=None):
    manifest=manifest.resolve()
    seen=set() if seen is None else seen
    if manifest in seen: raise ValueError('Cyclic manifest inheritance')
    seen.add(manifest)
    data=json.loads(manifest.read_text(encoding='utf-8'))
    inherited=[]
    if data.get('extends'):
        parent=(manifest.parent/data['extends']).resolve()
        if not parent.is_relative_to(manifest.parent): raise ValueError('Unsafe inherited manifest path')
        inherited=manifest_documents(parent,seen)
    return inherited+data['documents']

class LibraryIndex:
    def __init__(self, manifest: Path, doc_id=None):
        self.root = manifest.parent.resolve()
        self.docs, self.pages, self.passages = {}, {}, []
        self.pdf_figures = {}
        self.bags = []
        self.postings = defaultdict(list)
        entries = manifest_documents(manifest)
        if doc_id:
            entries=[entry for entry in entries if entry['id']==doc_id]
            if not entries: raise ValueError('Unknown document for indexing')
        for entry in entries:
            book_started = time.perf_counter()
            first_passage = len(self.passages)
            doc_id = entry['id']
            if not re.fullmatch(r'[a-z0-9-]+', doc_id) or doc_id in self.docs:
                raise ValueError('Each document needs a unique lowercase slug ID')
            if entry.get('format','pdf')=='html':
                doc,pages,passages=load_html_book(self.root,entry)
                self.docs[doc_id]=doc
                self.pages.update(pages)
                self.passages.extend(passages)
            else:
                path = (self.root / entry['file']).resolve()
                if not path.is_relative_to(self.root) or not path.is_file():
                    raise ValueError(f'Missing or unsafe document path for {doc_id}')
                with fitz.open(path) as pdf:
                    toc = [{'level': level, 'title': title, 'page': page} for level, title, page in pdf.get_toc() if 1 <= page <= len(pdf)]
                    self.docs[doc_id] = {**entry, 'path': path, 'page_count': len(pdf), 'toc': toc}
                    excluded = set(entry.get('exclude_search_pages', []))
                    directory=self.root/(doc_id+'-figures')
                    index=directory/'figures.json'
                    figures={}
                    by_page=defaultdict(list)
                    self.pdf_figures[doc_id]=figures
                    for fig in json.loads(index.read_text()) if index.exists() else []:
                        number=fig['number']
                        name=fig['png']
                        if not REFERENCE.fullmatch('Figure '+number) or name!='figure-'+number+'.png' or not (directory/name).is_file():
                            continue
                        figures[number]={**fig,'available':True,'alt':fig['alt_fr' if entry.get('language','').startswith('fr') else 'alt_en'],
                                         'local_url':f'/pdf-figures/{doc_id}/{name}'}
                        by_page[fig['page']].append(figures[number])
                    cache=directory/'blocks.jsonl.gz'
                    with ExitStack() as stack:
                        stream=stack.enter_context(gzip.open(cache,'rt',encoding='utf-8')) if cache.exists() else None
                        if stream and json.loads(next(stream))['sha256']!=hashlib.sha256(path.read_bytes()).hexdigest():
                            stream=None
                            figures.clear()
                            by_page.clear()
                        for number in range(1,len(pdf)+1):
                            blocks=json.loads(next(stream)) if stream else blocks_for(pdf[number-1],doc_id,entry.get("pdf_glyph_labels"))
                            for fig in by_page[number]:
                                caption=next((r for r in blocks if r['text']==fig['caption'] or
                                              (REFERENCE.match(r['text']) and REFERENCE.match(r['text'])[1]==fig['number'])),None)
                                if caption is None:
                                    caption=dict(id=f'p{len(blocks)}',doc=doc_id,page=number,text=fig['caption'],
                                                 rects=[fig['bbox']],label=blocks[0]['label'] if blocks else str(number))
                                    blocks.append(caption)
                                fig['target_id']=caption['id']
                                caption.setdefault('images',[]).append(fig)
                            for record in blocks:
                                images=record.get('images',[])[:]
                                for n in dict.fromkeys(REFERENCE.findall(record['text'])):
                                    if n in figures and figures[n] not in images:
                                        images.append(figures[n])
                                if images:
                                    record.update(images=images,has_figure=True)
                                if number not in excluded and (len(record['text'])>=55 or images):
                                    self.passages.append(record)
                            self.pages[doc_id,number]=blocks
            for passage in self.passages[first_passage:]:
                bag = Counter(tokens(passage['text']))
                i = len(self.bags)
                self.bags.append(bag)
                for term in bag:
                    self.postings[term].append(i)
            emit(event='book_index', book=doc_id, seconds=time.perf_counter()-book_started)
        self.lengths = [sum(b.values()) for b in self.bags]
        self.avg = sum(self.lengths)/max(1,len(self.lengths))

    def public_docs(self):
        return [{k:v for k,v in d.items() if k not in ('path','chapters')} for d in self.docs.values()]

    def search(self, query, doc_id=None, limit=10, queries=None, language=None, *, figures_only=False):
        scores = defaultdict(float)
        if not language:
            if is_english(query): language='en'
            elif set(re.findall(r"[\w]+",query.lower())) & FRENCH or expand(query): language='fr'
        languages={book:(d.get('language','en')[:2]) for book,d in self.docs.items()}
        native=set(tokens(query))
        translated=queries or {}
        words={lang:set(tokens(translated.get(lang,'')+' '+(expand(query) if lang=='en' else '')))
               for lang in ('en','fr')}
        for lang in words:
            if doc_id or lang==language or not queries or not language:
                words[lang].update(native)
        literal=defaultdict(float)
        for word in words['en'] | words['fr']:
            indices=self.postings.get(word,[])
            idf=math.log(1+(len(self.bags)-len(indices)+.5)/(len(indices)+.5))
            for i in indices:
                book=self.passages[i]['doc']
                lang=languages[book]
                if (doc_id and book!=doc_id) or word not in words.get(lang,()): continue
                frequency=self.bags[i][word]
                score=idf*frequency*2.5/(frequency+1.5*(.25+.75*self.lengths[i]/max(1,self.avg)))
                scores[i]+=score
                if word in native:
                    scores[i]+=score
                    literal[i]+=score
        if figures_only:
            scores={i:s for i,s in scores.items() if any(im.get('available') for im in self.passages[i].get('images',()))}
        if language and not doc_id and scores:
            preferred={i:s for i,s in scores.items() if languages[self.passages[i]['doc']]==language}
            # Keep the requested language when it also has substantive lexical support.
            if preferred and max(literal[i] for i in preferred)>=2.5 and max(preferred.values())>=.45*max(scores.values()):
                scores=preferred
        result, seen = [], Counter()
        for i in sorted(scores, key=scores.get, reverse=True):
            p = self.passages[i]
            if seen[(p['doc'],p['page'])] >= 3:
                continue
            result.append({**p,'score':round(scores[i],3)})
            seen[(p['doc'],p['page'])] += 1
            if len(result) >= limit:
                break
        return result

    def page(self, doc_id, number):
        if (doc_id, number) not in self.pages:
            raise KeyError('Unknown document or PDF page')
        return self.pages[(doc_id,number)]
