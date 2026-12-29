// kb digest and the comment-against-KB check (ai-routines D14): one routine writing VIC and CIA
// registers with known, two-valued, read-modify-write and unknown values, and a KERNAL call.
BasicUpstart2(start)
start:  sei
mc:     lda #$18
        sta $d016
        lda #$3b
        sta $d011
rmw:    lda $d016
        and #$ef
        sta $d016
irq:    lda #$01
        sta $d01a
ciaoff: lda #$7f
        sta $dc0d
two:    lda $fb
        and #$01
        tax
        lda vals,x
        sta $d018
unk:    lda $fc
        sta $d016
tstop:  lda $dc0e
        and #$fe
        sta $dc0e
call:   lda #$41
        jsr $ffd2
        cli
        rts
vals:   .byte $14, $18
