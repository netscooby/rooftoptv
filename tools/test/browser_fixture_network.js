// Only synthetic fixture names are blocked; real acceptance targets keep normal DNS.
function fixtureBrowserArgs({realDns = process.env.ROOFTOPTV_TEST_REAL_DNS === '1'} = {}) {
  const args = ['--disable-background-networking'];
  if (!realDns) args.push('--host-resolver-rules=MAP rooftoptv.test ~NOTFOUND, MAP *.rooftoptv.test ~NOTFOUND');
  return args;
}

module.exports = {fixtureBrowserArgs};
