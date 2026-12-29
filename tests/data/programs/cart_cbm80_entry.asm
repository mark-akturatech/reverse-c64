// cartridge, 8K at $8000 with the CBM80 signature: the KERNAL reset ($FCE2) runs LDX #$FF / SEI /
// TXS / CLD and calls the signature check at $FD02, which counts X from 5 down to 0 and leaves
// A = $C3 (the last signature byte compared), Z and C set, before the jump through ($8000). So
// the cold-start entry has X = $00 and A = $C3: neither branch below is ever taken
* = $8000
        .word start, start
        .byte $c3, $c2, $cd, $38, $30
start:  cpx #$00
        bne xleft
        cmp #$c3
        bne aleft
loop:   inc $d020
        jmp loop
xleft:  dec $d020
        jmp xleft
aleft:  dec $d021
        jmp aleft
* = $9fff
        .byte 0
