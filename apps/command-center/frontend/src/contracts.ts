export type Vec3 = [number,number,number];
export type Identity = {map_id:string;map_revision:string;map_hash:string;geometry_hash:string};
export type Lane = {lane_id:string;road_id:string;width_m:number;speed_limit_mps:number;sumo_length_m:number;geometry:Vec3[]};
export type Junction = {junction_id:string;position:Vec3};
export type Road = {road_id:string;from_junction:string|null;to_junction:string|null;internal:boolean};
export type Head = {id:string;tls:string;index:number;from_lane:string;to_lane:string;direction:string;position:Vec3};
export type ObserverMap = Identity & {session_id:string;canonical:{map_id:string;revision:string;georeference:{render_origin_sumo:Vec3;crs:string};roads:Road[];lanes:Lane[];junctions:Junction[];connections:{from_lane:string;to_lane:string;via_lane:string|null}[];buildings:{building_id:string;footprint:[number,number][]}[];devices:{device_id:string;kind:string;position:Vec3;lane_id:string|null}[]};signal_heads:Head[]};
export type Vehicle = {id:string;lane_id:string;type_id:string;front:Vec3;centre:Vec3;yaw:number;length_m:number;speed_mps:number};
export type Signal = {id:string;phase:number;state:string};
export type C2Event = {case:string;arm:"b0"|"event";phase:"BASELINE"|"WAITING"|"DRAINING"|"ACTIVE"|"RESTORED";start_s:number;end_s:number;active_s:number|null;restored_s:number|null;lanes:string[]};
export type Frame = Identity & {c2_event?:C2Event;schema_version:1;source:'SUMO';kind:'render_snapshot';run_id:string;tick:number;simulation_ms:number;step_ms:number;sent_ms:number;vehicles:Vehicle[];signals:Signal[];unavailable:string[]};
export type Metrics = {source:'SUMO';tick:number;run_id:string;vehicle_count:number;mean_speed_mps:number|null;stopped_count:number;stopped_below_mps:number;by_type:Record<string,number>;by_lane:Record<string,number>;signal_links:Record<string,string>};
export type Status = {state:string;fresh:boolean;session_id:string|null;map_id:string|null;run_id:string|null;tick:number|null;gaps:number;rejected:number;received_ms:number|null;heartbeat_age_ms:number|null;frame_age_ms:number|null;error:string|null};
export type Packet = {schema_version:1;status:Status;map_identity:(Identity & {session_id:string})|null;unchanged?:boolean;frame?:Frame|null;metrics?:Metrics|null};
export type Kind = 'IOC'|'EDGE_STATION'|'COMMAND_UAV'|'SIGNAL_UAV'|'GUIDE_UAV'|'SCOUT_UAV'|'GROUND_INFRASTRUCTURE'|'ZONE';
export type Spatial = {map_id:string;map_revision:string;map_hash:string;shape:'point'|'rectangle';coordinates:number[]};
export type RegistryInput = {kind:Kind;name:string;parent_id:string|null;zone_id:string|null;availability:'AVAILABLE'|'UNAVAILABLE'|'UNKNOWN';capabilities:string[];spatial:Spatial|null};
export type Entity = RegistryInput & {id:string;updated_at:string;provenance:'configured';observed_status:null};
export type EventRow={id:number;at:string;kind:string;detail:string};
export type AuditRow={id:number;at:string;action:string;entity_id:string;before_json:string;after_json:string};
export const kinds:Kind[]=['IOC','EDGE_STATION','COMMAND_UAV','SIGNAL_UAV','GUIDE_UAV','SCOUT_UAV','GROUND_INFRASTRUCTURE','ZONE'];
export const labels:Record<Kind,string>={IOC:'IOC',EDGE_STATION:'Trạm gác',COMMAND_UAV:'Command UAV',SIGNAL_UAV:'Signal UAV',GUIDE_UAV:'Guide UAV',SCOUT_UAV:'Scout UAV',GROUND_INFRASTRUCTURE:'Thiết bị mặt đất',ZONE:'Phân vùng'};
export const states:Record<string,string>={Standby:'Chờ Simulator',Connected:'Đã kết nối',Running:'Đang mô phỏng',Paused:'Tạm dừng',Stale:'Dữ liệu cũ',Disconnected:'Mất kết nối',Resynchronizing:'Đang đồng bộ',Error:'Lỗi kết nối'};
export const typeLabels:Record<string,string>={car:'Ô tô con',motorcycle:'Xe máy',truck:'Xe tải',bus:'Xe buýt'};
export function mapKey(i:Identity & {session_id?:string}):string{return JSON.stringify([i.session_id??'',i.map_id,i.map_revision,i.map_hash,i.geometry_hash]);}
export function sameMap(a:Identity,b:Identity):boolean{return a.map_id===b.map_id&&a.map_revision===b.map_revision&&a.map_hash===b.map_hash&&a.geometry_hash===b.geometry_hash;}
export function spatialMatches(s:Spatial,m:ObserverMap):boolean{return s.map_id===m.map_id&&s.map_revision===m.map_revision&&s.map_hash===m.map_hash;}
export function toLocal(p:Vec3,m:ObserverMap):[number,number]{const o=m.canonical.georeference.render_origin_sumo;return [p[0]-o[0],-(p[1]-o[1])];}
export function toSumo(p:[number,number],m:ObserverMap):[number,number]{const o=m.canonical.georeference.render_origin_sumo;return [p[0]+o[0],-p[1]+o[1]];}
export function signalColor(c:string):string{return c==='G'||c==='g'?'#15803D':c==='r'?'#DC2626':c==='y'||c==='Y'||c==='o'?'#B45309':'#64748B';}
export const finite=(x:unknown):x is number=>typeof x==='number'&&Number.isFinite(x);
export function frameMatches(f:Frame,m:ObserverMap,s:Status,metrics:Metrics|null):boolean{return f.schema_version===1&&f.kind==='render_snapshot'&&f.source==='SUMO'&&sameMap(f,m)&&s.session_id===m.session_id&&f.run_id===s.run_id&&f.tick===s.tick&&Number.isSafeInteger(f.tick)&&f.tick>=0&&f.simulation_ms===f.tick*f.step_ms&&Array.isArray(f.vehicles)&&f.vehicles.length<=10000&&Array.isArray(f.signals)&&!!metrics&&metrics.run_id===f.run_id&&metrics.tick===f.tick&&metrics.vehicle_count===f.vehicles.length;}
export function allowedParents(kind:Kind):Kind[]{switch(kind){case 'EDGE_STATION':case 'ZONE':return ['IOC'];case 'COMMAND_UAV':case 'GROUND_INFRASTRUCTURE':return ['EDGE_STATION'];case 'SIGNAL_UAV':case 'GUIDE_UAV':case 'SCOUT_UAV':return ['COMMAND_UAV','EDGE_STATION'];default:return [];}}
