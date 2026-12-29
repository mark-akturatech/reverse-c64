// irq_model: a two-handler raster chain: mainline arms line 50 and installs `top`; `top` arms
// line 250 and installs `bottom`, which arms line 50 and installs `top` again. So `top` runs at
// line 50 and `bottom` at line 250
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        lda #50
        sta $d012
        lda #$1b
        sta $d011
        lda #$01
        sta $d01a
        cli
        rts
top:    inc $d020
        lda #250
        sta $d012
        lda #<bottom
        sta $0314
        lda #>bottom
        sta $0315
        asl $d019
        jmp $ea81
bottom: dec $d020
        lda #50
        sta $d012
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        asl $d019
        jmp $ea31
