"""Validate reader-facing documentation and D3 screenshot provenance."""
import argparse, hashlib, json, re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
def verify(root):
    root=Path(root).resolve(); docs=root/'docs/vi'; pages=sorted(docs.glob('[0-9][0-9]_*.md'))
    assert len(pages)==12 and [p.name[:2] for p in pages]==[f'{n:02}' for n in range(1,13)],'12 numbered documents required'
    index=(docs/'README.md').read_text(encoding='utf-8');assert all(f']({p.name})' in index for p in pages),'index missing document'
    links=0
    for path in [root/'README.md',docs/'README.md',*pages,*sorted((root/'docs/development/GD0/GD0-E').glob('*.md'))]:
        text=path.read_text(encoding='utf-8');assert text.startswith('# '),str(path)
        for target in re.findall(r'\]\(([^)]+)\)',text):
            if target.startswith(('https://','http://','#','mailto:')):continue
            p=(path.parent/target.split('#',1)[0]).resolve();assert p.is_relative_to(root) and p.exists(),f'broken link: {path.relative_to(root)} -> {target}';links+=1
    prov=json.loads((root/'docs/development/GD0/GD0-E/ACCEPTED_PROVENANCE.json').read_text(encoding='utf-8'))
    images=prov['D3']['screenshots'];assert len(images)==4,'screenshot provenance'
    for name,row in images.items():
        p=root/'docs/assets/screenshots'/name;b=p.read_bytes();assert b.startswith(b'\x89PNG\r\n\x1a\n') and hashlib.sha256(b).hexdigest()==row['sha256'],f'screenshot changed: {name}'
    return {'status':'PASS','numbered_docs':len(pages),'local_links':links,'screenshots':len(images),'scope':'link targets and exact image bytes; not a subjective UX or translation certification'}
def main():
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path);a=p.parse_args();r=verify(ROOT);s=json.dumps(r,indent=2,ensure_ascii=False);print(s)
    if a.output:a.output.write_text(s,encoding='utf-8')
if __name__=='__main__':main()
