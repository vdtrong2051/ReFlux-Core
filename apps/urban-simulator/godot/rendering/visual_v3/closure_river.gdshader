shader_type spatial;
render_mode unshaded, cull_disabled;
// Same world-coordinate color on every water tile. No mesh-normal, derivative, or shadow discontinuity.
varying vec2 world_xz;
void vertex(){ world_xz=(MODEL_MATRIX*vec4(VERTEX,1.0)).xz; }
void fragment(){
    vec2 p=world_xz;
    float broad=0.5+0.5*sin(dot(p,vec2(0.012,0.009))+sin(dot(p,vec2(-0.007,0.015)))*0.9);
    float ripple=sin(dot(p,vec2(0.103,0.071))+TIME*0.38+sin(dot(p,vec2(-0.037,0.061)))*1.4);
    float fine=sin(dot(p,vec2(-0.16,0.12))-TIME*0.22);
    ALBEDO=mix(vec3(0.095,0.255,0.295),vec3(0.16,0.37,0.40),broad)+vec3(0.008)*(ripple+fine);
}
