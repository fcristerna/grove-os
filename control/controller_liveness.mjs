// Only the controller holds the write end of this dedicated, inherited pipe.
// EOF/Error retires the whole sandboxed backend even if its broker went away
// while the HTTP listener still had work. No signal, polling or network grant.
import { Socket } from 'node:net';

const controller = new Socket({ fd: 5, readable: true, writable: false });
const retire = () => process.exit(1);
controller.once('end', retire);
controller.once('error', retire);
controller.once('data', retire);
controller.unref();
controller.resume();
