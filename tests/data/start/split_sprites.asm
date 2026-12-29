// A bitmap above and text below, split by a wait on $D012 in the main loop, and one sprite shown
// three times a frame: moved, coloured and pointed anew each time, once doubled in size and once
// behind the picture.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda $dc0d
        ldx #0
fill:   txa
        .for (var i = 0; i < 32; i++) {
        sta $2000 + i * $100,x
        eor #$0f + i
        }
        lda #$61
        sta $0c00,x
        sta $0d00,x
        sta $0e00,x
        lda #$20
        sta $0400,x
        sta $0500,x
        txa
        sta $0600,x
        sta $06e8,x
        lda #7
        sta $da00,x
        sta $dae8,x
        inx
        beq filled
        jmp fill
filled: ldx #63
shape:  txa
        eor #$5a
        sta $0b00,x
        lda #$ff
        sta $0b40,x
        dex
        bpl shape
        lda #1
        sta $d015
loop:   lda #40
        jsr line
        lda #$3b
        sta $d011
        lda #$38
        sta $d018
        lda #6
        sta $d020
        lda #0
        sta $d017
        sta $d01d
        sta $d01b
        ldx #100
        lda #60
        ldy #1
        jsr sprite
        lda #$2c
        sta $0ff8
        lda #110
        jsr line
        lda #1
        sta $d017
        sta $d01d
        ldx #180
        lda #120
        ldy #7
        jsr sprite
        lda #$2d
        sta $0ff8
        lda #170
        jsr line
        lda #$1b
        sta $d011
        lda #$15
        sta $d018
        lda #2
        sta $d020
        lda #0
        sta $d021
        sta $d017
        sta $d01d
        lda #1
        sta $d01b
        ldx #60
        lda #190
        ldy #5
        jsr sprite
        lda #$2c
        sta $07f8
        lda #251
        jsr line
        jmp loop
sprite: stx $d000
        sta $d001
        sty $d027
        rts
line:   cmp $d012
        bne line
        rts
