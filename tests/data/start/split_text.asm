// A screen split in three by a chain of raster interrupts: a status line in the ROM's letters on
// black, a play field in multicolour characters of its own that scrolls sideways, and text in
// extended colours below. Each handler acknowledges with ASL $D019 and sets the next line.
BasicUpstart2(start)
.const chars = $3000
start:  sei
        ldx #0
fill:   txa
        sta $0400,x
        sta $0500,x
        sta $0600,x
        sta $06e8,x
        and #15
        sta $d800,x
        sta $d900,x
        sta $da00,x
        sta $dae8,x
        txa
        asl
        eor #$1b
        sta chars,x
        sta chars + $100,x
        eor #$66
        sta chars + $200,x
        sta chars + $300,x
        sta chars + $400,x
        sta chars + $500,x
        sta chars + $600,x
        sta chars + $700,x
        inx
        bne fill
        lda #$7f
        sta $dc0d
        lda $dc0d
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        lda #20
        sta $d012
        lda #$1b
        sta $d011
        lda #1
        sta $d01a
        cli
wait:   lda $dc00
        and #$10
        bne wait
        inc $d020
        jmp wait
top:    asl $d019
        lda #6
        sta $d022
        lda #2
        sta $d023
        lda #5
        sta $d024
        lda #$1b
        sta $d011
        lda #$08
        sta $d016
        lda #$15
        sta $d018
        lda #0
        sta $d020
        sta $d021
        lda #82
        ldx #<field
        ldy #>field
        jmp next
field:  asl $d019
        lda #$1c
        sta $d018
        lda #$14
        sta $d016
        lda #11
        sta $d021
        lda #14
        sta $d020
        lda #178
        ldx #<below
        ldy #>below
        jmp next
below:  asl $d019
        lda #$5b
        sta $d011
        lda #$08
        sta $d016
        lda #$15
        sta $d018
        lda #9
        sta $d020
        sta $d021
        lda #20
        ldx #<top
        ldy #>top
next:   sta $d012
        stx $0314
        sty $0315
        jmp $ea81
