// numbers that stand for something: colors, addresses in short, kinds of thing
.const ptr = $fb
* = $1000
start:  lda #$01                // a color
        sta $d020
        sta $d021
        lda #$00                // clears a cell and sets a color: a number
        sta $02
        sta $d022
        lda $dd00
        and #$fc
        ora #$02
        sta $dd00               // the VIC's bank at $4000
        lda #$00
        sta ptr
        ldy #>$5800
        sty ptr + 1
        ldy #$00
        tya
clear:  sta (ptr),y
        iny
        bne clear
        ldx #$0e                // stored behind a branch
        lda $06
        beq show
        ldx #$02
show:   stx $d020
again:  ldx #$01
next:   lda pages - 1,x         // counted from 1: the base lies in the code before the table
        sta ptr + 1
        lda #$ff
        sta (ptr),y
        lda sets - 1,x
        sta $d018
        lda hues - 1,x
        sta $d027
        lda kinds - 1,x
        cmp #$0d                // a kind
        bne other
        inc $03
other:  lda $04
        cmp #$0d                // another thing with the same number
        bne on
        inc $05
on:     inx
        cpx #$04
        bne next
        jmp again
pages:  .byte $58, $60, $68
sets:   .byte $06, $08, $0a
hues:   .byte $00, $01, $0e
kinds:  .byte $0d, $08, $0d
