// Three voices of seven bytes each, stepped with X = 0, 7, 14: one record array of three fields
// used (+0, +3, +4). `pair` is two plain tables indexed by 0..2.
BasicUpstart2(start)
start:  ldx #2
clear:  lda first,x
        sta $0400,x
        lda second,x
        sta $0410,x
        dex
        bpl clear
loop:   ldx #0
        jsr voice
        ldx #7
        jsr voice
        ldx #14
        jsr voice
        jmp loop
voice:  dec length,x
        bne held
        lda #8
        sta length,x
        inc position,x
held:   ldy position,x
        lda notes,y
        sta pitch,x
        sta $d400,x
        rts
notes:  .byte $11, $16, $1c, $22
first:  .byte 1, 2, 3
second: .byte 4, 5, 6
length: .byte 8
        .byte 0, 0
position: .byte 0
pitch:  .byte 0
        .byte 0, 0
        .fill 14, 0
after:  .byte $60
