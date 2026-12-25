// One authenticated envelope per application, environment and config version.
// Only anonymous pipes carry key material. Never log process input or errors.
'use strict'
const fs = require('node:fs')
const crypto = require('node:crypto')
try {
  const input = fs.readFileSync(0)
  const key = input.subarray(0, 32)
  const n = input.readUInt32BE(32)
  const context = input.subarray(36, 36 + n)
  const data = input.subarray(36 + n)
  if (n < 1 || context.length !== n || !data.length) throw new Error()
  if (process.argv[2] === 'seal') {
    const iv = crypto.randomBytes(12)
    const cipher = crypto.createCipheriv('aes-256-gcm', key, iv)
    cipher.setAAD(context)
    const ciphertext = Buffer.concat([cipher.update(data), cipher.final()])
    process.stdout.write(Buffer.concat([iv, ciphertext, cipher.getAuthTag()]))
  } else if (process.argv[2] === 'open' && data.length > 28) {
    const decipher = crypto.createDecipheriv('aes-256-gcm', key, data.subarray(0, 12))
    decipher.setAAD(context)
    decipher.setAuthTag(data.subarray(-16))
    process.stdout.write(Buffer.concat([decipher.update(data.subarray(12, -16)), decipher.final()]))
  } else throw new Error()
} catch {
  process.exitCode = 1
}
