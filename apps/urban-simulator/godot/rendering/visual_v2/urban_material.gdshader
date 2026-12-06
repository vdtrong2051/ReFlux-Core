shader_type spatial;
render_mode cull_disabled, diffuse_burley, specular_schlick_ggx;
// World-space mapping of existing authoritative triangles. No generated road grid.
uniform int layer_kind = 0; // 0 ground, 1 GIS infrastructure, 2 buildings, 3 water, 4 native road
uniform sampler2D asphalt_color : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D asphalt_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D asphalt_rough : filter_linear_mipmap, repeat_enable;
uniform sampler2D concrete_color : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D concrete_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D concrete_rough : filter_linear_mipmap, repeat_enable;
uniform sampler2D paving_color : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D paving_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D paving_rough : filter_linear_mipmap, repeat_enable;
uniform sampler2D grass_color : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D grass_normal : hint_normal, filter_linear_mipmap, repeat_enable;
uniform sampler2D grass_rough : filter_linear_mipmap, repeat_enable;
varying vec3 wp;
varying vec3 wn;
varying vec4 tint;
void vertex(){
    wp=(MODEL_MATRIX*vec4(VERTEX,1.0)).xyz;
    wn=normalize(MODEL_NORMAL_MATRIX*NORMAL);
    tint=COLOR;
}
void fragment(){
    vec3 n=normalize(wn);
    // Use planar coordinates selected by dominant axis, no mesh UV requirement.
    bool horizontal=abs(n.y)>0.55;
    vec2 uv=horizontal?wp.xz:(abs(n.x)>abs(n.z)?wp.zy:wp.xy);
    vec3 base=tint.rgb;
    float rough=0.92;
    vec3 bump=vec3(0.0,0.0,1.0);
    float strength=0.0;
    if(layer_kind==4 || (layer_kind==1 && distance(base,vec3(0.42,0.45,0.48))<0.075)){
        vec2 t=uv/5.0;
        base=texture(asphalt_color,t).rgb*0.85;
        rough=texture(asphalt_rough,t).r;
        bump=texture(asphalt_normal,t).rgb*2.0-1.0;strength=0.30;
    }else if(layer_kind==1 && distance(base,vec3(0.74,0.72,0.67))<0.075){
        vec2 t=uv/2.0;base=texture(paving_color,t).rgb;
        rough=texture(paving_rough,t).r;bump=texture(paving_normal,t).rgb*2.0-1.0;strength=0.40;
    }else if(layer_kind==1 && distance(base,vec3(0.50,0.52,0.54))<0.075){
        vec2 t=uv/3.0;base=texture(concrete_color,t).rgb*0.85;
        rough=texture(concrete_rough,t).r;bump=texture(concrete_normal,t).rgb*2.0-1.0;strength=0.22;
    }else if(layer_kind==0){
        vec2 t=uv/7.0;vec3 grass=texture(grass_color,t).rgb;
        base=mix(base,grass,0.78);rough=texture(grass_rough,t).r;
        bump=texture(grass_normal,t).rgb*2.0-1.0;strength=0.18;
    }else if(layer_kind==2){
        vec2 t=uv/3.0;vec3 wall=texture(concrete_color,t).rgb;
        base=mix(base,base*wall*1.8,0.48);rough=texture(concrete_rough,t).r;
        bump=texture(concrete_normal,t).rgb*2.0-1.0;strength=0.13;
        if(!horizontal){
            vec2 grid=uv/vec2(2.7,3.25);vec2 cell=fract(grid);
            float px=max(fwidth(grid.x),fwidth(grid.y));float detail=1.0-smoothstep(0.10,0.48,px);
            float w=step(0.19,cell.x)*(1.0-step(0.80,cell.x))*step(0.26,cell.y)*(1.0-step(0.79,cell.y))*detail;
            float frame=step(0.14,cell.x)*(1.0-step(0.85,cell.x))*step(0.20,cell.y)*(1.0-step(0.84,cell.y))*detail;
            base=mix(base,vec3(0.69,0.70,0.67),frame*0.85);
            base=mix(base,vec3(0.095,0.19,0.24),w);rough=mix(rough,0.24,w);
        }
    }else if(layer_kind==3){
        float a=sin(wp.x*0.36+wp.z*0.19+TIME*0.8);
        float b=sin(wp.x*0.15-wp.z*0.44-TIME*0.65);
        base=mix(vec3(0.045,0.19,0.22),vec3(0.10,0.34,0.38),0.5+0.2*a+0.2*b);
        bump=normalize(vec3(a*0.15,b*0.14,1.0));strength=1.0;rough=0.22;
        SPECULAR=0.65;
    }
    // Convert the planar perturbation to view space; original geometry remains unchanged.
    if(strength>0.0){
        vec3 tx=horizontal?vec3(1,0,0):(abs(n.x)>abs(n.z)?vec3(0,0,1):vec3(1,0,0));
        tx=normalize(tx-n*dot(n,tx));vec3 ty=normalize(cross(n,tx));
        vec3 nn=normalize(n+strength*(tx*bump.x+ty*bump.y));
        NORMAL=normalize((VIEW_MATRIX*vec4(nn,0.0)).xyz);
    }
    ALBEDO=clamp(base,vec3(0.0),vec3(1.0));ROUGHNESS=clamp(rough,0.12,1.0);
}
