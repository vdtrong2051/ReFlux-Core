import {cpSync,mkdirSync} from 'node:fs';
mkdirSync('public/vendor/cesium',{recursive:true});
cpSync('node_modules/cesium/Build/Cesium','public/vendor/cesium',{recursive:true});
