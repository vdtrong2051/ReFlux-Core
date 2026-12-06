shader_type spatial;
render_mode cull_disabled, diffuse_burley, specular_schlick_ggx;
// World-space mapping of existing authoritative triangles. No generated road grid.
uniform float urban_ground = 0.0;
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
float v3_noise(vec2 x){
    vec2 i=floor(x), f=fract(x);f=f*f*(3.0-2.0*f);
    float a=fract(sin(dot(i,vec2(127.1,311.7)))*43758.5453);
    float b=fract(sin(dot(i+vec2(1,0),vec2(127.1,311.7)))*43758.5453);
    float c=fract(sin(dot(i+vec2(0,1),vec2(127.1,311.7)))*43758.5453);
    float d=fract(sin(dot(i+vec2(1,1),vec2(127.1,311.7)))*43758.5453);
    return mix(mix(a,b,f.x),mix(c,d,f.x),f.y);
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
        // Preserve the source park/land classification. Non-park urban ground is muted, not grass.
        float park=1.0-smoothstep(.08,.18,distance(tint.rgb,vec3(.46,.60,.36)));
        float field=1.0-smoothstep(.06,.13,distance(tint.rgb,vec3(.67,.71,.47)));
        float grassy=clamp(park+field*(1.0-urban_ground),0.0,1.0);
        vec2 t=uv/4.5;vec3 grass=texture(grass_color,t).rgb;
        float detail=1.0-smoothstep(.06,.35,max(length(dFdx(t)),length(dFdy(t))));
        vec3 urban=vec3(.46,.45,.40)*(0.92+.16*v3_noise(wp.xz*.075));
        vec3 soil=mix(vec3(.38,.42,.31),urban,urban_ground);
        base=mix(soil,mix(vec3(.26,.37,.20),grass*.63,.22*detail),grassy);
        rough=.94;bump=texture(grass_normal,t).rgb*2.0-1.0;strength=.08*grassy*detail;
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
            base=mix(base,vec3(0.17,0.25,0.29),w*.72);rough=mix(rough,0.36,w);
        }
    }else if(layer_kind==3){
        vec2 p=wp.xz;float t=TIME;
        float broad=v3_noise(p*.017+vec2(t*.012,-t*.009));
        float a=v3_noise(p*.19+vec2(t*.035,t*.012));
        float b=v3_noise(p*.13+vec2(-t*.02,t*.03)+vec2(31.0,7.0));
        float fine=1.0-smoothstep(.10,.65,max(length(dFdx(p*.19)),length(dFdy(p*.19))));
        base=mix(vec3(.045,.16,.20),vec3(.09,.255,.28),broad);
        base+=vec3(.014)*(a+b-1.0)*fine;
        bump=normalize(vec3((a-.5)*.17*fine,(b-.5)*.14*fine,1.0));strength=.52;rough=.30;
        SPECULAR=.55;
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
