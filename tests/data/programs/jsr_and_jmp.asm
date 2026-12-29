// state: `sub` is called with A = $00 and jumped to with A = $01: both arms of its BEQ run
BasicUpstart2(start)
start:  lda #$00
        jsr sub
        lda #$01
        jmp sub
sub:    cmp #$00
        beq zero
        inc $d020
        rts
zero:   dec $d020
        rts
