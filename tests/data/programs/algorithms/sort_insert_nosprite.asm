// KB snippet sorting/insertion-sort-of-sprite-order-by-y, as written (KickAssembler).
// Harness: the order list in zero page (the excerpt stores it with `STY sortorder,X`) set up, a call, then unrolled code that copies the sorted keys to the screen, not a sprite register (variant sort); the order list, keys, temporaries and `MAX_SPR`.
BasicUpstart2(start)
.label sortorder = $f0
.const MAX_SPR = 8
start:  .for (var i = 0; i < 8; i++) {
            lda #i
            sta sortorder+i
        }
        jsr sortit
        .for (var i = 0; i < 8; i++) {
            ldy sortorder+i
            lda spry,y
            sta $0400+i
        }
        rts
sortit:
                ldx #$00
                txa
sortloop:       ldy sortorder,x
                cmp spry,y
                beq noswap2
                bcc noswap1
                stx temp1
                sty temp2
                lda spry,y
                ldy sortorder-1,x
                sty sortorder,x
                dex
                beq swapdone
swaploop:       ldy sortorder-1,x
                sty sortorder,x
                cmp spry,y
                bcs swapdone
                dex
                bne swaploop
swapdone:       ldy temp2
                sty sortorder,x
                ldx temp1
                ldy sortorder,x
noswap1:        lda spry,y
noswap2:        inx
                cpx #MAX_SPR
                bne sortloop
        rts
.label temp1 = $02
.label temp2 = $03
spry:   .byte 90, 50, 200, 70, 120, 60, 180, 100
