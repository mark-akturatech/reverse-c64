// machine state: a counted loop's index keeps its range past the eight values a set holds.
// X counts 0 to 9, the loop leaves with X = 10, and the store reaches `buf` to `buf+9`: `marker`,
// the byte after them, keeps its value.
BasicUpstart2(start)
start:  lda #$05
        sta marker
        ldx #0
loop:   lda #0
        sta buf,x
        inx
        cpx #$0a
        bne loop
after:  lda marker
        sta $d020
        rts
buf:    .fill 10, 0
marker: .byte 0
