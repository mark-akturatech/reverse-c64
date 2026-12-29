// A small program as a cracked copy leaves it in memory: a message nobody reads, a routine of the
// crack's own hooked over one of its instructions, filler, bytes nothing explains, code nothing
// reaches, and a byte that looks spare and is read.
.const count = $20
.const level = $21

*=$0810 "program"
start:  lda #0
        sta count
        lda level           // (whoever started the program had set it)
        sta $0400
main:   jsr wait
        inc count
        lda count
        and #7
        tax
        lda colors,x
call:   jsr hook            // was: sta $d020, nop-free: the crack's jsr lies over it
        lda count
        and #$0f
        tax
        lda odd,x           // (only the last of its 16 bytes is hard to see)
        sta $0401
        lda colors+3
        sta $d021
        jmp main
wait:   lda $d012
        cmp #$80
        bne wait
!:      lda $d012
        cmp #$80
        beq !-
        rts
unused: lda #7              // nothing leads here
        sta $0402
        rts
colors: .byte 0,2,4,6,8,10,12,14
gap:    .fill 40, 0
odd:    .byte 1,2,3,4,5,6,7,8,9,10,11,12,13,14,15
last:   .byte $e7           // looks spare: read once in sixteen turns
loose:  .byte $9d,$13,$77,$fe,$41,$92,$5b,$c8,$3e
tail:   ldx #3              // moved up when the bytes in front of it go
        rts

*=$0c00 "the crack's"
hook:   sta $d020
        inc $0403
        rts
.encoding "screencode_upper"
credit: .text "CRACKED BY THE TESTING CREW"
        .byte $ff,$00,$ff
more:   .text "GREETINGS TO NOBODY AT ALL"
