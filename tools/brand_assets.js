// Render code-native Rooftop TV vector assets. Requires sharp in the developer toolchain.
// The approved reference PNG is preserved unchanged and is not used as raster input.
const sharp = require('sharp');
const path = require('node:path');
const fs = require('node:fs');
const root = path.resolve(__dirname, '..');
async function render(input, output, width, height) {
  const dest = path.join(root, output); fs.mkdirSync(path.dirname(dest), {recursive:true});
  await sharp(path.join(root, input)).resize(width,height,{fit:'contain',background:'#0f1c27'}).png().toFile(dest);
}
(async()=> {
  const tvBannerOnly = process.argv.includes('--tv-banner-only');
  if (!tvBannerOnly) {
    for (const [density,size] of Object.entries({mdpi:48,hdpi:72,xhdpi:96,xxhdpi:144,xxxhdpi:192}))
      await render('assets/launcher.svg',`android/app/src/main/res/mipmap-${density}/ic_launcher.png`,size,size);
    await render('assets/wordmark.svg','android/app/src/main/res/drawable-nodpi/startup_logo.png',1024,540);
  }
  await render('assets/tv-launcher.svg','android/app/src/main/res/drawable-xhdpi/tv_launcher_banner.png',640,360);
  if (tvBannerOnly) return;
  const svg=fs.readFileSync(path.join(root,'assets/roof-mark.svg'),'utf8').replace('viewBox="0 0 512 512"','width="324" height="324" viewBox="0 0 512 512"');
  await sharp(Buffer.from(svg)).resize(324,324).extend({top:54,bottom:54,left:54,right:54,background:{r:0,g:0,b:0,alpha:0}}).png().toFile(path.join(root,'android/app/src/main/res/drawable-xxhdpi/launcher_foreground.png'));
})().catch(e=>{console.error(e);process.exitCode=1});
