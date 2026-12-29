// Bytes under the I/O area: the chips' registers are named as registers whatever the image holds
// at their addresses; the RAM there is named only where I/O is banked out (run-hardening D9).
BasicUpstart2(start)

.label ptr = $fb
.label work = $fd

*=$0900
start:  sei
        lda #<handler
        sta $0314
        lda #>handler
        sta $0315
        cli
in:     sta $d020               // I/O in
bars:   lda $d012
        cmp #$40
        bne bars
        ldx #14
voices: lda #0
        sta $d400,x             // the three voices
        txa
        sec
        sbc #7
        tax
        bpl voices
        ldx #3
shadow: lda shadows-1,x
past:   sta $d3ff,x             // the base is one below the first register
        dex
        bne shadow
        lda #<$d828
col_lo: sta work
        lda #>$d828
        sta work+1
        ldy #39
        lda #1
colour: sta (work),y
        dey
        bpl colour
        sei
        lda #$34
        sta $01
        ldx #7
out:    lda under,x             // I/O out: the table beneath the border register
        sta $0400,x
        dex
        bpl out
        jsr both
        lda #$37
        sta $01
        jsr both
        cli
        lda $0428
        pha
        lda $01
        and #$f8
        ora $0429               // nobody knows these bits
        sta $01
unk:    sta $d022
        pla
        lda #$37
        sta $01
        jmp bars

both:   lda #0
mixed:  sta $d021
        rts

handler:
        lda $dc00
        sta ptr
        lda $dc01
        sta ptr+1
        ldy #0
        lda $0427
wild:   sta (ptr),y             // an unknown byte to an unknown address
        lda $dc0d
hbord:  inc $d020
        jmp $ea31

shadows: .byte 1, 2, 3

*=$cc40
        .fill $3c0, 0           // unused bytes up to the edge
        .fill $20, 0
under:  .byte 1, 2, 3, 4, 5, 6, 7, 8
*=$d800
        .fill 64, $aa
*=$e000
        .fill 16, $55
