// Added by solopreneur's vendor patch. This copy ships without assets/photos/img, so a script about to read files listed
// in assets/photos names them here and reads them from the folder this returns instead: downloaded from upstream, at the
// commit this copy was made from. The folder is temporary because the skill's own may be read-only.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

export async function downloadPhotos(files) {
  const [, commit] = fs.readFileSync(new URL('../../_VENDOR.md', import.meta.url), 'utf8').match(/Pinned commit\*\*: (\w+)/);
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'taste-skill-photos-'));
  process.on('exit', () => fs.rmSync(dir, { recursive: true, force: true }));
  fs.mkdirSync(path.join(dir, 'img'));
  await Promise.all(files.map(async (file) => {
    try {
      const r = await fetch(`https://cdn.jsdelivr.net/gh/Leonxlnx/taste-skill@${commit}/skills/taste-skill/assets/photos/${file}`, { signal: AbortSignal.timeout(60000) });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const bytes = Buffer.from(await r.arrayBuffer());
      if (bytes.toString('latin1', 8, 12) !== 'WEBP') throw new Error('not a WebP file');
      fs.writeFileSync(path.join(dir, file), bytes);
    } catch (e) {
      console.error(`photograph ${file} could not be downloaded: ${e.message}`);
      process.exitCode = 1; // the script goes on with the sizes it has, but never reports that as success
    }
  }));
  return dir;
}
