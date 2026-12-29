// routines: two routines jump into one shared exit that neither owns; the exit calls `put`
BasicUpstart2(start)
start:  jsr one
        jsr two
        rts
one:    lda #1
        jmp tail
two:    lda #2
tail:   jsr put
        rts
put:    sta $d020
        rts
