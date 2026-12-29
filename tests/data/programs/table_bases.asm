// Tables read past their base: one counted from 1, one filled from its second entry, one the code
// only indexes, one whose length nobody knows, and a tail two routines share.
BasicUpstart2(start)
.label xpos = $30
.label order = $60
start:  jsr init
        ldy $0427               // (nobody knows it)
        jsr read
        ldx $0428
        jsr show
        jsr left
        jsr right
        jmp start

init:   ldx #7
clear:  lda #0
        sta xpos,x
        lda #1
        sta order,x
        dex
        bpl clear
        ldx #3
fill:   lda #9
        sta xpos+1,x
        dex
        bpl fill
        rts

read:   ldx #1
twice:  inc flags,x
        dex
        bpl twice
        lda flags-1,y
        clc
        adc $50
        sta $50
        lda rows+1,y            // (entries of two bytes; only the base is named)
        clc
        adc rows,y
        sta $51
        rts

show:   lda xpos,x
        sta $0402
        ldy order,x
        sty $0403
        rts

left:   lda #1
        bne shared
right:  lda #2
        jmp shared
        .byte $a7
flags:  .byte 1, 2
rows:   .byte $13, $57, $9b, $df, $02
shared: sta $0404
        lda $0429
        beq quiet
        inc $0405
quiet:  rts
