// KB snippet sprite-multiplexing/index-list-bubble-sort-of-sprites-by-y, converted to
// KickAssembler (label colons, `//` comments). Harness: a call, then unrolled code that copies the sorted keys to the screen, not a sprite register (variant sort);
// the order list (in zero page: the excerpt stores it with `STY sort+1,X`), keys and count.
BasicUpstart2(start)
.label sort = $f0
start:  .for (var i = 0; i < 8; i++) {
            lda #i
            sta sort+i
        }
        jsr sortit
        .for (var i = 0; i < 8; i++) {
            ldy sort+i
            lda ypos,y
            sta $0400+i
        }
        rts
sortit:
       ldx #$00         // init x index to 00
loop1: ldy sort+1,x     // load y index from linked list plus 1
loop2: lda ypos,y       // load a with y position for that index
       ldy sort,x       // load y index from linked list
       cmp ypos,y       // compare yposition(index+1,x) to yposition(index,x)
       bcc swap         // if yposition(index,x) is less than yposition(index+1,x) then swap the indexes
       inx              // if more than, increment index
       cpx maxspr+1     // checked all ypositions?
       bne loop1        // no
       beq end          // yes
swap:
       lda sort+1,x     // swap yposition(index+1,x) with yposition(index,x)
       sta sort,x
       sty sort+1,x
       tay
       dex
       bpl loop2        // if not first sprite loop to main
       inx              // correct index
       beq loop1        // restart sort from sprite(index+1,x)
end:
        rts
ypos:   .byte 90, 50, 200, 70, 120, 60, 180, 100
maxspr: .byte 8, 7
