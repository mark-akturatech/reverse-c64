// idioms: one variable compared with constants, a handler per value (BEQ, and BNE over a JMP);
// value 2 is only the initial value: no writer stores it
BasicUpstart2(start)
start:  jsr run
        lda #0
        sta mode
        jsr run
        lda #1
        sta mode
        jsr run
        rts
run:    lda mode
        cmp #0
        beq ha
        cmp #1
        beq hb
        cmp #2
        bne other
        jmp hd
other:  jmp hc
ha:     inc $d020
        rts
hb:     inc $d021
        rts
hc:     dec $d020
        rts
hd:     dec $d021
        rts
mode:   .byte 2
