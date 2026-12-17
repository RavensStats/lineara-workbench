// Encodes recorded lessons for the Tutorials page: each <lesson>.webm from record-tutorials.mjs becomes
// frontend/public/tutorials/<lesson>.mp4, plus a poster <lesson>.jpg. Each caption logged in
// <lesson>.cues.json is voiced with the best voice available (narration.mjs; so a lesson can be
// re-voiced without re-recording it) and mixed in when the caption appears. A line longer than its
// caption's time on screen is sped up to fit (at most 1.3x). Needs ffmpeg on the PATH.
//
//   cd e2e && node encode-tutorials.mjs <recordings dir> [lesson,lesson]
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { prepare, VOICE } from './narration.mjs'

const [dir, only] = process.argv.slice(2)
const OUT = resolve(import.meta.dirname, '../frontend/public/tutorials')
const wanted = only?.split(',')
const ffmpeg = (args) => execFileSync('ffmpeg', ['-v', 'error', '-y', ...args], { stdio: 'inherit' })
const duration = (file) =>
  Number(execFileSync('ffprobe', ['-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', file]).toString())

for (const file of readdirSync(dir).filter((name) => name.endsWith('.webm'))) {
  const lesson = file.slice(0, -5)
  if (wanted && !wanted.includes(lesson)) continue
  const video = join(dir, file)
  const cuesFile = join(dir, `${lesson}.cues.json`)
  const length = duration(video) // the voice is padded to exactly this (an open-ended pad buffers the whole video)
  const logged = existsSync(cuesFile) ? JSON.parse(readFileSync(cuesFile, 'utf8')) : []
  const voices = logged.length ? prepare(logged.map((cue) => cue.text), join(dir, 'voice')) : {}
  const cues = logged
    .filter((cue) => voices[cue.text])
    .map((cue, i, all) => {
      const room = (all[i + 1]?.at ?? length) - cue.at - 0.2 // until the next caption appears
      const tempo = Math.min(1.3, Math.max(1, voices[cue.text].seconds / room))
      if (voices[cue.text].seconds / room > 1.3) console.warn(`${lesson}: "${cue.text}" overruns its caption`)
      return { ...cue, wav: voices[cue.text].wav, tempo }
    })
  // Two threads each way: the default (one per core) runs out of memory on small machines.
  const inputs = ['-threads', '2', '-i', video, ...cues.flatMap((cue) => ['-i', cue.wav])]
  const picture = ['-c:v', 'libx264', '-threads', '2', '-preset', 'slow', '-crf', '30', '-r', '15', '-pix_fmt', 'yuv420p', '-movflags', '+faststart']
  if (cues.length) {
    // Each caption's voice starts when the caption appears; together they make one mono track.
    const delays = cues.map((cue, i) => `[${i + 1}:a]${cue.tempo > 1 ? `atempo=${cue.tempo.toFixed(3)},` : ''}aresample=24000,adelay=${Math.round(cue.at * 1000)}:all=1[a${i}]`)
    const mix = `${cues.map((_, i) => `[a${i}]`).join('')}amix=inputs=${cues.length}:normalize=0:dropout_transition=0,volume=0.8,alimiter=limit=0.9,apad=whole_dur=${length}[voice]`
    ffmpeg([...inputs, '-filter_complex', [...delays, mix].join(';'), '-map', '0:v', '-map', '[voice]',
      ...picture, '-c:a', 'aac', '-b:a', '64k', '-ac', '1', '-t', String(length), join(OUT, `${lesson}.mp4`)])
  } else {
    ffmpeg(['-threads', '2', '-i', video, ...picture, '-an', join(OUT, `${lesson}.mp4`)])
  }
  ffmpeg(['-ss', String(Math.round(length * 0.45 * 100) / 100), '-i', video, '-frames:v', '1', '-q:v', '8',
    '-vf', 'scale=800:-1', join(OUT, `${lesson}.jpg`)])
  console.log(`${lesson}: ${cues.length} spoken captions (${VOICE}), ${cues.filter((cue) => cue.tempo > 1).length} sped up`)
}
