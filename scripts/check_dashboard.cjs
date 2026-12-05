/* Retired entry point: verify the unified-workspace compatibility journey. */
const {checkLegacyRedirect}=require('./check_legacy_redirects.cjs');
checkLegacyRedirect({route:'/dashboard',port:18765,directory:'dashboard'})
  .catch(error=>{console.error(error);process.exitCode=1;});
