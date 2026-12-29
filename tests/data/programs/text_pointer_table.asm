// resolve and render: a word table of string pointers read with one index, each string read
// up to its $FF terminator. The terminator loop gives each string its extent, the text
// detector its kind: the strings are text, and the table is `.word` of their labels. The
// message number comes from outside the program, so nothing bounds the index
BasicUpstart2(start)
start:  lda $c100
        asl
        tay
        lda msgs,y
        sta $fb
        lda msgs+1,y
        sta $fc
        ldy #0
show:   lda ($fb),y
        cmp #$ff
        beq done
        sta $c000,y
        iny
        bne show
done:   jmp start
msgs:   .word woe, gone, again
        .encoding "petscii_upper"
woe:    .text "OH, WOE! YOUR SPELLS ARE GONE!"
        .byte $ff
gone:   .text "THE DARK SIDE HAS WON THE DAY"
        .byte $ff
again:  .text "PRESS FIRE TO PLAY AGAIN NOW"
        .byte $ff
