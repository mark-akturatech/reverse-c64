// KB snippet bitmap-graphics/integer-circle-octant-loop-with-an-error-accumulator, converted
// to KickAssembler from Merlin (label colons, `//` comments, mnemonics in lower case; `X`, `Y`, `R` renamed `xc`, `yc`,
// `rad`, the zero-page cells its comments say). Harness: the radius, a call, and `PLOT8` (a mark
// per pass that keeps A and X).
BasicUpstart2(start)
.label yc = $fb
.label xc = $fc
.label rad = $fd
start:  lda #20
        sta rad
        jsr circle
        rts
circle:
ldx rad
ldy #00
sty yc
txa
loop:   jsr PLOT8	// Eight-way symmetric plot
sec 		// Might not need this depending on PLOT8
inc yc		// Y is in zero page
sbc yc
bcs loop
dex
stx xc		// X is also in zero-page
adc xc		// Carry is already clear
cpx yc
bcs loop
jsr PLOT8	// Catch the last point
        rts
PLOT8:  pha
        txa
        pha
        ldy yc
        sta $0400,y
        pla
        tax
        pla
        rts
