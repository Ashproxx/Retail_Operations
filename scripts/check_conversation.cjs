/* Retired entry point: verify the unified-workspace compatibility journey. */
const {checkLegacyRedirect}=require('./check_legacy_redirects.cjs');
checkLegacyRedirect({route:'/assistant',port:18766,directory:'conversation'})
  .catch(error=>{console.error(error);process.exitCode=1;});
