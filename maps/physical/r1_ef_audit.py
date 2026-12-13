"""Verify every compiled tile before browser launch; optional software QA images."""
import argparse, collections, math, json
from pathlib import Path
import numpy as np
from pyproj import Transformer
from .r1_ef import digest, read, write, need

def audit(scene):
    scene=Path(scene);m=read(scene/'manifest.json');counts=collections.Counter();triangles=collections.Counter();total=0;paths=set();min_area=float('inf');bad=0
    for t in m['tiles']:
        p=scene/t['path'];need(t['path'] not in paths and p.resolve().is_relative_to(scene.resolve()),'duplicate or unsafe tile');paths.add(t['path']);need(digest(p)==t['sha256'] and p.stat().st_size==t['bytes']==t['vertices']*12,'tile hash or length');a=np.fromfile(p,dtype='<f4').astype(float).reshape(-1,3,3);need(len(a)==t['triangles'],'triangle count');need(np.isfinite(a).all(),'nonfinite mesh');areas=np.linalg.norm(np.cross(a[:,1]-a[:,0],a[:,2]-a[:,0]),axis=1)*.5;min_area=min(min_area,float(areas.min()));bad+=int((areas<=1e-10).sum());cursor=0
        for g in t['groups']:
            need(g['start']==cursor and g['count']>0 and g['count']%3==0,'group partition');cursor+=g['count']
        need(cursor==t['vertices'],'group size');need(np.linalg.norm(a.reshape(-1,3),axis=1).max()<=t['radius']+.002,'tile sphere bounds');counts[t['layer']]+=1;triangles[t['layer']]+=len(a);total+=t['bytes']
    need(dict(counts)==m['counts'] and dict(triangles)==m['triangles'],'manifest totals');need(not bad,'degenerate exported triangle');need(digest(scene/'building_inventory.json')==m['inventory_sha256'],'building inventory hash');inv=read(scene/'building_inventory.json');need(len(inv)==m['building_count']==len({(x['source_layer'],x['source_id']) for x in inv}),'footprint inventory mismatch');need(collections.Counter(x['layer'] for x in inv)==m['building_layers'],'conflict inventory mismatch');need(abs(sum(x['area_m2'] for x in inv)-m['footprint_area_m2'])<.001,'area accounting')
    report=dict(status='PASS_BINARY_MESH_INTEGRITY',tiles=len(paths),triangles=sum(triangles.values()),bytes=total,degenerate=bad,minimum_triangle_area_m2=min_area,counts=dict(counts),triangles_by_layer=dict(triangles),building_inventory_count=len(inv),default_visible_triangles=sum(n for k,n in triangles.items() if k not in m['default_hidden']),default_visible_tiles=sum(n for k,n in counts.items() if k not in m['default_hidden']));write(scene/'R1_EF_MESH_AUDIT.json',report);return report

def preview(scene,out):
    # Orthographic diagnostic using exported ECEF mesh, not a Cesium screenshot.
    from PIL import Image, ImageDraw
    from numba import njit
    @njit
    def raster(v,dep,color,indices,W,H):
        canvas=np.empty((H,W,3),np.uint8);canvas[:,:,:]=np.array([203,217,227],np.uint8);zbuf=np.full((H,W),-1e30)
        for k in indices:
            x0,y0=v[k,0];x1,y1=v[k,1];x2,y2=v[k,2];det=(y1-y2)*(x0-x2)+(x2-x1)*(y0-y2)
            if abs(det)<1e-12:continue
            for y in range(max(0,int(math.floor(min(y0,y1,y2)))),min(H,int(math.ceil(max(y0,y1,y2)))+1)):
                for x in range(max(0,int(math.floor(min(x0,x1,x2)))),min(W,int(math.ceil(max(x0,x1,x2)))+1)):
                    a=((y1-y2)*(x+.5-x2)+(x2-x1)*(y+.5-y2))/det;b=((y2-y0)*(x+.5-x2)+(x0-x2)*(y+.5-y2))/det;c=1-a-b
                    if min(a,b,c)<-1e-7:continue
                    z=a*dep[k,0]+b*dep[k,1]+c*dep[k,2]
                    if z>zbuf[y,x]:zbuf[y,x]=z;canvas[y,x]=color[k]
        return canvas
    scene=Path(scene);out=Path(out);out.mkdir(parents=True,exist_ok=True);m=read(scene/'manifest.json');tr=Transformer.from_crs(4978,4979,always_xy=True);utm=Transformer.from_crs(4326,32649,always_xy=True);center=np.array(utm.transform(*m['focus']));origin=np.asarray(m['origin_utm49n']);chunks=[];colors=[];layers=[]
    for t in m['tiles']:
        if t['layer'] in m['default_hidden']:continue
        a=np.fromfile(scene/t['path'],dtype='<f4').astype(float).reshape(-1,3)+t['origin'];lon,lat,z=tr.transform(*a.T);x,y=utm.transform(lon,lat);p=np.c_[x,y,z].reshape(-1,3,3);chunks.append(p)
        for g in t['groups']:
            c=tuple(int(g['color'][i:i+2],16) for i in (1,3,5));colors.extend([c]*(g['count']//3));layers.extend([t['layer']]*(g['count']//3))
    mesh=np.concatenate(chunks);rgb=np.asarray(colors);lay=np.asarray(layers)
    for name,focus,range_m,az,elev in [('district_top',origin,2450,0,90),('hue_oblique',center,850,135,32),('hue_close',center,430,225,18)]:
        a=math.radians(az);e=math.radians(elev);f=np.array([math.sin(a)*math.cos(e),math.cos(a)*math.cos(e),math.sin(e)]);right=np.array([math.cos(a),-math.sin(a),0]);up=np.cross(right,f);q=mesh-np.array([*focus,0]);qmean=q.mean(axis=1);px=q@right;py=q@up;depth=qmean@f;W,H=1600,1100;scale=(W-60)/range_m;v=np.stack([W/2+px*scale,H/2-py*scale],axis=-1);keep=(v[:,:,0].max(1)>=0)&(v[:,:,0].min(1)<=W)&(v[:,:,1].max(1)>=0)&(v[:,:,1].min(1)<=H);indices=np.where(keep)[0];indices=indices[np.argsort(depth[indices])];norm=np.cross(mesh[:,1]-mesh[:,0],mesh[:,2]-mesh[:,0]);norm/=np.maximum(np.linalg.norm(norm,axis=1)[:,None],1e-12);sun=np.array([-.45,-.35,.82]);shade=.72+.28*np.clip(norm@sun,0,1);shade[np.isin(lay,['markings','water','terrain'])]=1.;c=(rgb*shade[:,None]).astype('uint8');
        img=Image.fromarray(raster(v,q@f,c,indices,W,H));d=ImageDraw.Draw(img)
        d.rectangle((0,0,W,52),fill='#f7f8fa');d.text((18,12),'ReFlux '+m.get('revision','R1-E/F')+'  |  '+name.replace('_',' ').upper()+'  |  exported mesh preview (not Cesium)',fill='#203047');d.text((18,30),'LoD1 height estimates / physical road candidates / modeled supports / not surveyed',fill='#52616b');img.save(out/(name+'.png'))

def main():
    p=argparse.ArgumentParser();p.add_argument('--scene',required=True);p.add_argument('--preview');a=p.parse_args();print(json.dumps(audit(a.scene),indent=2));
    if a.preview:preview(a.scene,a.preview)
if __name__=='__main__':main()
