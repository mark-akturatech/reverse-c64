// graphics-decode: sprites kept as 54 bytes a frame and copied to the block the VIC shows, a
// character set and a screen moved to where they are shown (the screen in four parts that
// overlap), multicolour chosen per character by colour RAM. Nothing shows the stored bytes
BasicUpstart2(start)
.label ptr = $fb
start:  sei
        ldx #0
!:      lda glyphs,x
        sta $2000,x
        lda cells,x
        sta $0400,x
        lda cells+250,x
        sta $0400+250,x
        lda cells+500,x
        sta $0400+500,x
        lda cells+750,x
        sta $0400+750,x
        lda inks,x
        sta $d800,x
        lda inks+250,x
        sta $d800+250,x
        lda inks+500,x
        sta $d800+500,x
        lda inks+750,x
        sta $d800+750,x
        inx
        bne !-
        lda #$18
        sta $d018
        sta $d016
        lda #6
        sta $d021
        lda #2
        sta $d022
        sta $d025
        lda #3
        sta $d023
        sta $d026
        lda #7
        sta $d027
        lda #1
        sta $d015
        sta $d01c
        lda #100
        sta $d000
        sta $d001
        lda #$c0
        sta $07f8
        lda #0
        sta count
main:   lda $d012
        cmp #250
        bne main
        inc count
        lda count
        lsr
        lsr
        lsr
        and #3
        tax
        lda lo,x
        sta ptr
        lda hi,x
        sta ptr+1
        ldy #53
!:      lda (ptr),y
        sta $3000,y
        dey
        bpl !-
!:      lda $d012
        cmp #250
        beq !-
        jmp main
count:  .byte 0
lo:     .fill 4, <(frames + i * 54)
hi:     .fill 4, >(frames + i * 54)
        .align $100
frames: .for (var f = 0; f < 4; f++) .fill 54, f * 16 + 27
glyphs: .fill 256, mod(i * 37 + 1, 256)
cells:  .fill 1000, mod(i, 32)
inks:   .fill 1000, mod(i, 2) == 0 ? 1 : 10
