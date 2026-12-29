// vic_layout: a raster split: the handler at `top` shows charset $2000 ($D018 = $18), the
// handler at `bottom` the ROM set ($15); each layout names the handler that makes it
BasicUpstart2(start)
start:  sei
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        lda #$01
        sta $d01a
        cli
        rts
top:    lda #$18
        sta $d018
        lda #<bottom
        sta $0314
        lda #>bottom
        sta $0315
        lda #200
        sta $d012
        asl $d019
        jmp $ea81
bottom: lda #$15
        sta $d018
        lda #<top
        sta $0314
        lda #>top
        sta $0315
        lda #50
        sta $d012
        asl $d019
        jmp $ea31
