// Added by solopreneur's vendor patch. This copy ships without assets/photos/img, so a script about to read photographs
// from that folder names them here first: the missing ones are downloaded from upstream, at the commit this copy was
// made from, and stay on disk.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const SKILL = fileURLToPath(new URL('../..', import.meta.url));

export async function downloadPhotos(names) {
  const [, commit] = fs.readFileSync(path.join(SKILL, '_VENDOR.md'), 'utf8').match(/Pinned commit\*\*: (\w+)/);
  const dir = path.join(SKILL, 'assets', 'photos', 'img');
  await Promise.all(names.filter((name) => !fs.existsSync(path.join(dir, name))).map(async (name) => {
    try {
      const r = await fetch(`https://cdn.jsdelivr.net/gh/Leonxlnx/taste-skill@${commit}/skills/taste-skill/assets/photos/img/${name}`, { signal: AbortSignal.timeout(60000) });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      const bytes = Buffer.from(await r.arrayBuffer());
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, name), bytes);
    } catch (e) { console.error(`photograph ${name} could not be downloaded: ${e.message}`); }
  }));
}
