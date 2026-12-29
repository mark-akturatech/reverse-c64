// graphics-decode: the interrupt that sets $D018 is on before the mainline selects the VIC's bank,
// so the registers' values also meet the bank of the start, whose bytes are other data
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$7f
        sta $dc0d
        lda $dc0d
        lda #40
        sta $d012
        lda #$1b
        sta $d011
        lda #1
        sta $d01a
        cli
        ldx #0
!:      txa
        and #63
        sta $7400,x
        sta $7500,x
        sta $7600,x
        inx
        bne !-
        lda $dd00
        and #$fc
        ora #2
        sta $dd00
!:      lda other,x
        eor other+256,x
        sta $02
        inx
        jmp !-
irq:    pha
        lda #$d8
        sta $d018
        lda #1
        sta $d021
        asl $d019
        pla
        rti
* = $2000
other:  .fill 2048, mod(i * 91 + floor(i / 7), 256)
* = $6000
glyphs: .fill 512, mod(i * 37 + 1, 256)
