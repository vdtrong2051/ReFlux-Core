import { defineConfig } from 'vite';
export default defineConfig({server:{host:'127.0.0.1',port:5173,strictPort:true,proxy:{'/api':{target:'http://127.0.0.1:8767',ws:true,changeOrigin:false},'/health':'http://127.0.0.1:8767','/ready':'http://127.0.0.1:8767'}},preview:{host:'127.0.0.1',port:5173,strictPort:true}});
