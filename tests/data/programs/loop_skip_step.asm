// A DEX/BPL loop whose body jumps over part of itself to the step (play-sessions D4): the
// `lda table,x` before the step sees X = $10 down to 0, never the $FF the loop exits with.
BasicUpstart2(start)
start:  ldx #$10
loop:   lda flags,x
        bmi skip
read:   lda table,x
        sta $0400,x
skip:   dex
        bpl loop
        rts
flags:  .fill 17, 0
table:  .fill 17, i
