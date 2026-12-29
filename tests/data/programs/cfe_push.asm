// `redirect` replaces its return address with `there-1`: every way out of it goes to `there`,
// so the bytes after `jsr redirect` are never walked.
BasicUpstart2(start)
start:  jsr redirect
        .byte $02,$02,$02      // never runs: redirect returns to there-1
there:  inc $d020
        jmp start
redirect: pla
        pla
        lda #>(there-1)
        pha
        lda #<(there-1)
        pha
        rts
