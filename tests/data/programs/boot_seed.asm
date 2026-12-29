// boot_seed: a BASIC line that POKEs a zero-page pointer and a table byte before its SYS; the
// code steps the pointer (so it is written) and reads the table byte BASIC left
*=$0801
        .word line2, 10
        .byte $97                       // POKE
        .text "251,0:"
        .byte $97
        .text "252,4:"
        .byte $97
        .text "4096,7:"
        .byte $9e                       // SYS
        .text "2096"
        .byte 0
line2:  .word 0
*=$0830
start:  ldy #0
        lda #1
fill:   sta ($fb),y                     // the pointer BASIC set: $0400
        iny
        bne fill
        inc $fc                         // the program writes the pointer
seen:   lda $1000                       // the byte BASIC poked
        sta $d020
        jmp *
