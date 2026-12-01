import sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'apps/urban-simulator/backend')]
from urban_world.world import asset_check
if __name__=='__main__':
    assets=asset_check();assert len(assets)==5
    print('[PASS] five B07-pinned Kenney packs, models, textures, licenses')
