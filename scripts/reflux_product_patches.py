from pathlib import Path

def swap(s,a,b):
    if s.count(a)!=1:raise RuntimeError('Patch anchor changed: '+a[:120])
    return s.replace(a,b,1)

def server_patch(s):
    s=swap(s,'on_ready=None,gui_mode=None):','on_ready=None,gui_mode=None,product=None):')
    s=swap(s,"    controller=WorkspaceController(catalog,lambda s,n:SumoAdapter(s,install,out/f'sumo-{n}.log'),initial)","    factory=lambda s,n:SumoAdapter(s,install,out/f'sumo-{n}.log')\n    controller=product.controller(catalog,factory,initial) if product is not None else WorkspaceController(catalog,factory,initial)")
    s=swap(s,"    if observer_port is not None and mode=='manual' and catalog[initial][0].map_revision=='r4':","    if product is None and observer_port is not None and mode=='manual' and catalog[initial][0].map_revision=='r4':")
    s=swap(s,'        active=True;clients+=1','        active=True;clients+=1\n        if product is not None:product.reconnect()')
    s=swap(s,'            await send_owner_payload(ws,data)',"            if product is not None and data.get('kind')=='map':await product.send_map(ws,controller,data)\n            else:await send_owner_payload(ws,data)")
    s=swap(s,'                    if mid in prepared_scenes:',"                    if product is not None:gd2_scene,prepared=product.scene(controller)\n                    elif mid in prepared_scenes:")
    s=swap(s,"                await asyncio.wait_for(ws.send(json.dumps(gd2_scene,separators=(',',':'),allow_nan=False)),5)","                if product is not None:\n                    if not gd2_scene.get('identity'):raise RuntimeError('product prepared scene missing')\n                    await product.send_scene(ws,controller)\n                else:await asyncio.wait_for(ws.send(json.dumps(gd2_scene,separators=(',',':'),allow_nan=False)),5)")
    return s

def workspace_patch(raw,fragment):
    s=raw.decode('utf-8')
    for a,b in [
      ('button(h,"ReFlux GD2",gd2_open)','button(h,"Hạ tầng ReFlux",gd2_open)'),
      ('button(h,"Thoát",request_exit)','button(h,"Đổi bản đồ",product_open)\n    button(h,"Thoát",request_exit)'),
      ('t.add_child(label("Kịch bản",15,true,false))','t.add_child(label("Kịch bản",15,true,false))\n    product_name=label(OS.get_environment("REFLUX_PRODUCT_LABEL"),15,false,false);product_name.custom_minimum_size=Vector2(218,0);product_name.clip_text=true;t.add_child(product_name)'),
      ('choice.item_selected.connect(select_scenario);t.add_child(choice)','choice.item_selected.connect(select_scenario);t.add_child(choice);choice.hide()'),
      ('column.add_child(label("ReFlux GD2 · Hạ tầng mô phỏng",20))','column.add_child(label("ReFlux · Hạ tầng mô phỏng",20))'),
      ('func accept_map_page(data: Dictionary) -> Variant:\n','func accept_map_page(data: Dictionary) -> Variant:\n    if data.get("kind")=="product_static":\n        product_static(data);return null\n'),
      ('elif not managed_ready and connected and not geometry.is_empty() and test_error.is_empty():','elif not managed_ready and product_is_ready():'),
      ('                    managed_ready=true','                    managed_ready=true\n                    product_write_ready()\n                    if not product_test_started and OS.has_environment("REFLUX_PRODUCT_TEST_PLAN"):\n                        product_test_started=true;product_test.call_deferred()'),
      ('if not pending.is_empty() and now-pending_at>15000:','if not pending.is_empty() and now-pending_at>120000:'),
    ]:s=swap(s,a,b)
    return (s+'\n'+fragment+'\n').encode('utf-8')
