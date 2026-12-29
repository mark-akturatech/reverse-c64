## Behaviour comparison

- result: FAIL (8 behaviour, 0 timing differences)
- build: `build/restore.prg` (restore) against `cmp_run.vsf`
- recorder: machine; frames: 20 of 20; input script: none
- compared: 64428 RAM bytes, 1000 screen cells, 1024 colour RAM cells, 92 chip registers
- differences: behaviour 8, timing 0
- launcher cells neither run touched, not compared: 100
- source digest it was made from: <digest>
- the rendered source is unchanged since: the result applies
- note: no kernal, basic, chargen ROM image: a run that enters one stops there
- note: the build's clock is set to the original's at the handover

| cell | kind | class | original | build | last writer (original) | last writer (build) |
|---|---|---|---|---|---|---|
| $D01A | register | behaviour | $01 | $00 | not written | not written |
| $D020 | register | behaviour | $F1 | $0E | $083B inc | not written |
| $D800 | colour | behaviour | $03 | $0E | $0844 sta | not written |
| $01F3 | ram | behaviour | $2C | $00 | $083A pha | not written |
| $01F5 | ram | behaviour | $34 | $2E | interrupt entry | not written |
| $0400 | screen | behaviour | $05 | $30 | $0834 sta | $0834 sta |
| $084E | ram | behaviour | $06 | $30 | $082E inc | $082E inc |
| $084F | ram | behaviour | $13 | $00 | $083E inc | not written |

