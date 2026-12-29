// state: `a` ends with LDA #$01 and runs into `b`, which is also called with A = $00; `b`'s entry
// joins the state after the LDA, so both arms of its BEQ run
BasicUpstart2(start)
start:  lda #$00
        jsr b
        jsr a
        rts
a:      inc $d021
        lda #$01
b:      cmp #$00
        beq zero
        inc $d020
        rts
zero:   dec $d020
        rts
