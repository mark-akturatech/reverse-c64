// vic_layout (data-static-faults): the program sets $D018 and then the bank in one setup block,
// and a subroutine called before and after it (and from the raster interrupt) clears the raster
// bit of $D011 by read-modify-write, as does a second such store. The bank and $D018 change
// together: the screen is never at $0000 (start bank, new $D018) or at $C400 (new bank, start
// $D018), and the two read-modify-write stores keep the text mode the machine starts in, so the
// charset at $F000 is known.
BasicUpstart2(start)
start:  sei
        lda #<irq
        ldx #>irq
        jsr arm
        lda #$0c
        sta $d018
        lda $dd00
        and #$fc
        sta $dd00
        lda #<irq
        ldx #>irq
        jsr arm
        lda #$35
        sta $01
        cli
        lda #$10
        sta $c3f8
loop:   jmp loop
arm:    sta $fffe
        stx $ffff
        lda #$f8
        sta $d012
        lda $d011
        and #$7f
        sta $d011
        lda #$01
        sta $d01a
        rts
irq:    pha
        txa
        pha
        lda $d011
        and #$7f
        sta $d011
        lda #<irq
        ldx #>irq
        jsr arm
        asl $d019
        pla
        tax
        pla
        rti
        * = $c400 "shape"
shape:  .fill 64, i * 3
        * = $f000 "glyphs"
glyphs: .fill 256, <(i * 37 + (i >> 3))
