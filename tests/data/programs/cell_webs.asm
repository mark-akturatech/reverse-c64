// lifetime webs at instruction level: `two` uses $03 for two values that never meet (two webs
// in one routine); `$04` is written by `setv` and read on entry by `getv` (one shared web), and
// `getv` then reuses $04 for a value of its own (a second, local web).
BasicUpstart2(start)
start:  jsr setv
loop:   jsr two
        jsr getv
        jmp loop
two:    lda $d012
        sta $03
        lda $03
        sta $0400
        lda $d011
        sta $03
        lda $03
        sta $0401
        rts
setv:   lda #$05
        sta $04
        rts
getv:   lda $04
        sta $0402
        lda #$07
        sta $04
        lda $04
        sta $0403
        lda #$05
        sta $04
        rts
