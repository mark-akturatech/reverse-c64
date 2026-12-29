// vector_tracking: a ring of two raster handlers through $FFFE with the KERNAL banked out. The
// mainline installs `top` once; `top` installs `bottom`, `bottom` installs `top` again. `top`
// has a proving writer (the mainline), so it is proven whatever is known of `bottom`'s code,
// and `bottom` then follows from `top`. With the weakest writer deciding, each handler is only
// as proven as the other one, and a run that first shows their code as a guess keeps it one
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #$7f
        sta $dc0d
        lda $dc0d
        lda #<top
        sta $fffe
        lda #>top
        sta $ffff
        lda #50
        sta $d012
        lda #$1b
        sta $d011
        lda #$01
        sta $d01a
        cli
wait:   jmp wait
top:    pha
        inc $d020
        lda #250
        sta $d012
        lda #<bottom
        sta $fffe
        lda #>bottom
        sta $ffff
        asl $d019
        pla
        rti
bottom: pha
        dec $d020
        lda #50
        sta $d012
        lda #<top
        sta $fffe
        lda #>top
        sta $ffff
        asl $d019
        pla
        rti
