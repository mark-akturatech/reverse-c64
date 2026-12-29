// A BASIC line the macro would not write (two bytes more behind it), and characters the VIC reads
// where they lie: the source has a piece with a start address behind the label SYS names.
*=$0801
        .byte $0c, $08, $0a, $00, $9e, $20
        .text "2064"
        .byte 0, 0, 0, 0, 0
start:  sei
        lda #$18            // screen $0400, characters $2000
        sta $d018
        ldx #7
!:      lda chars,x
        sta $0400,x
        dex
        bpl !-
        jmp *
*=$2000
chars:  .byte $3c, $42, $a5, $81, $a5, $99, $42, $3c
        .byte $18, $3c, $7e, $ff, $7e, $3c, $18, $00
