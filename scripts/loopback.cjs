// Loaded into the official suite by client.sh: its servers listen on 127.0.0.1 and not on every address.
//
// On every address a server can get a port that another program already has on 127.0.0.1, and then that program answers
// what is sent to `localhost`. On one and the same address the system does not let that happen.
const { Server } = require("node:net");
const listen = Server.prototype.listen;
Server.prototype.listen = function (port, ...rest) {
  return typeof port === "number" && typeof rest[0] !== "string" ? listen.call(this, port, "127.0.0.1", ...rest) : listen.call(this, port, ...rest);
};

// The suite asks for the port right after `listen`, which with an address is too early only because Node looks up even
// what is no name. So that is answered at once.
const dns = require("node:dns");
const lookup = dns.lookup;
dns.lookup = function (name, ...rest) {
  if (name !== "127.0.0.1") return lookup.call(this, name, ...rest);
  const done = rest.pop();
  return rest[0]?.all ? done(null, [{ address: name, family: 4 }]) : done(null, name, 4);
};
