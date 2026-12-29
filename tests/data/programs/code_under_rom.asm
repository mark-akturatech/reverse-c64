// walk: code under the BASIC ROM, each piece reached by a jump from the piece before. An
// instruction walked for the first time has no state yet; read under the power-on port, its
// jump goes to the ROM and the next piece waits a whole round for the state to say otherwise,
// one round a piece. It takes the port of the instruction the walk came from instead.
* = $9fe0
start:  sei
        lda #$36
        sta $01
        jmp hop0
* = $a000
hop0:   inc $d020
        jmp hop1
        .byte 0, 0
hop1:   inc $d021
        jmp hop2
        .byte 0, 0
hop2:   jsr sub
        jmp hop3
        .byte 0, 0
hop3:   inc $d020
        jmp hop4
        .byte 0, 0
hop4:   inc $d021
        jmp hop5
        .byte 0, 0
hop5:   jsr sub
        jmp hop6
        .byte 0, 0
hop6:   inc $d020
        jmp hop7
        .byte 0, 0
hop7:   jmp hop7
sub:    dec $d020
        rts
