// cartridge, 8K at $8000: a table it shows and a second copy of it that nothing reads
* = $8000
        .word start, start
        .byte $c3, $c2, $cd, $38, $30
start:  sei
        ldx #$00
loop:   lda table,x
        sta $d020
        inx
        cpx #$10
        bne loop
        ldx #$00
        jmp loop
table:  .byte 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15
        .fill 32, 0
copy:   .byte 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15
