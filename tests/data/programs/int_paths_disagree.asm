// idioms: command $80 fetches one byte on one path and two on another, so its argument count
// cannot be derived; command $81 takes one argument
BasicUpstart2(start)
.label p = $fb
start:  lda #<data
        sta p
        lda #>data
        sta p+1
run:    jsr fetch
        cmp #$80
        beq odd
        cmp #$81
        beq one
        rts
odd:    jsr fetch
        bmi skip
        jsr fetch
skip:   sta $d020
        jmp run
one:    jsr fetch
        sta $d021
        jmp run
fetch:  ldy #0
        lda (p),y
        inc p
        bne f1
        inc p+1
f1:     rts
data:   .byte $81, 1, $80, $ff, $81, 2, 0
