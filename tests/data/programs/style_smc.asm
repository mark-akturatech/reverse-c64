// house-style: a loop whose immediate operand the program rewrites (an `smc__` argument
// label), a loop head inside the routine (an `l:` code label) and a patch writer with no
// label of its own (named `lbl+N` in the annotation)
BasicUpstart2(start)
start:  ldx #$00
loop:   lda #$00                // operand patched below
        sta $0400,x
        inc loop+1
        inx
        cpx #$10
        bne loop
        jsr flash
        rts
flash:  inc $d020
        rts
