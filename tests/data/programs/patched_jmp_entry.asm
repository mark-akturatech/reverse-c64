// state: a patched JMP goes to `sub` with A = $01; `sub` is also called with A = $00
BasicUpstart2(start)
start:  lda #<sub
        sta jmpop+1
        lda #>sub
        sta jmpop+2
        lda #$00
        jsr sub
        lda #$01
jmpop:  jmp done
done:   rts
sub:    cmp #$00
        beq zero
        inc $d020
        rts
zero:   dec $d020
        rts
