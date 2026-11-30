"""Original-page rendering and exact source-block overlays, following Kysely's reader."""
from functools import lru_cache
import math
import re
import threading
import time
from timing import emit
import fitz
from retrieval import expand, tokens

PDF_LOCK=threading.RLock()

@lru_cache(maxsize=10)
def page_png(path, number, scale, book=None):
    started = time.perf_counter()
    try:
        with PDF_LOCK, fitz.open(path) as pdf:
            page=pdf[number-1]
            return page.get_pixmap(matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,alpha=False).tobytes('png')
    finally:
        emit(event='png_render', book=book or path, page=number, scale=scale, seconds=time.perf_counter()-started)

def resolution(value):
    try: scale=float(value)
    except (ValueError,TypeError):raise ValueError('Invalid image resolution') from None
    if not math.isfinite(scale) or not 1<=scale<=3.5:raise ValueError('Invalid image resolution')
    return round(scale*2)/2

def page_data(index, doc_id, number, ids=(), query=''):
    blocks=index.page(doc_id,number)
    requested=set(ids)
    selected=[b for b in blocks if b['id'] in requested]
    query=' '.join(query.split())[:200]
    boxes=[]
    if not selected and query:
        # Page searches highlight real matches; bilingual fallback selects matching source blocks.
        with PDF_LOCK, fitz.open(index.docs[doc_id]['path']) as pdf:
            page=pdf[number-1]
            phrases=[query]
            phrases.extend(re.findall(r'[\wÀ-ÿ-]{3,}',expand(query)))
            phrases.extend(re.findall(r'[\wÀ-ÿ-]{3,}',query))
            seen=set()
            for phrase in dict.fromkeys(phrases):
                for rect in page.search_for(phrase)[:60]:
                    key=tuple(round(v,2) for v in rect)
                    if key in seen:continue
                    seen.add(key)
                    boxes.append({'x':rect.x0/page.rect.width*100,'y':rect.y0/page.rect.height*100,
                                  'w':rect.width/page.rect.width*100,'h':rect.height/page.rect.height*100})
            words=set(tokens(query+' '+expand(query)))
            selected=[b for b in blocks if words.intersection(tokens(b['text']))]
    if requested or not boxes:
        boxes=[r for b in selected for r in b['rects']]
    selected_ids={b['id'] for b in selected}
    french=index.docs[doc_id].get('language','en').startswith('fr')
    figures=[f for f in index.pdf_figures.get(doc_id,{}).values() if f['page']==number]
    captions={f['target_id'] for f in figures}
    for figure in figures:
        box=figure['bbox']
        members={figure['target_id']}
        description=figure['caption']
        if figure['crop']!='page':
            for block in blocks:
                if block['id'] not in captions and block['rects'] and all(box['x']<=r['x'] and box['y']<=r['y']
                        and r['x']+r['w']<=box['x']+box['w']
                        and r['y']+r['h']<=box['y']+box['h'] for r in block['rects']):
                    members.add(block['id'])
            prefix=''
            if figure['alt_source']=='ai':
                prefix='Description générée par IA. ' if french else 'AI-generated description. '
            description=f"Figure {figure['number']}. {prefix}"+figure['alt_fr' if french else 'alt_en']
        first=next(i for i,b in enumerate(blocks) if b['id'] in members)
        caption=next(b for b in blocks if b['id']==figure['target_id'])
        replacement={**caption,'text':description,'rects':[box] if figure['crop']!='page' else caption['rects']}
        blocks=blocks[:first]+[replacement]+[b for b in blocks[first:] if b['id'] not in members]
        if selected_ids.intersection(members):
            selected_ids.add(caption['id'])
    selected=[b for b in blocks if b['id'] in selected_ids]
    with PDF_LOCK,fitz.open(index.docs[doc_id]['path']) as pdf:
        size=pdf[number-1].rect
        width,height=size.width,size.height
    return {'page':number,'doc':doc_id,'width':width,'height':height,
            'page_count':index.docs[doc_id]['page_count'],
            'language':index.docs[doc_id].get('language','en-CA'),
            'blocks':blocks,'boxes':boxes[:240],'selected_ids':[b['id'] for b in selected],
            'passage_texts':[b['text'] for b in selected],
            'text':'\n\n'.join(b['text'] for b in blocks)}
