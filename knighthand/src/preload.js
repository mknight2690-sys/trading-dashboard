const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('kh', {
  onState: cb => ipcRenderer.on('state', (e, s) => cb(s)),
  onFast: cb => ipcRenderer.on('fast', (e, s) => cb(s)),
  mode: live => ipcRenderer.invoke('mode', live),
  pause: p => ipcRenderer.invoke('pause', p),
  voice: on => ipcRenderer.invoke('voice', on),
  autostart: on => ipcRenderer.invoke('autostart', on),
  openFolder: () => ipcRenderer.invoke('openFolder'),
});
