// state: the decimal flag where one path sets it. The program has a `SED`, so D is only what
// the paths to an instruction say. After the join of the path with `SED` and the one without,
// D is unknown and `ADC #40` gives an unknown sum. After `CLD` it is binary again.
BasicUpstart2(start)
start:  lda $dc04
        bmi join
        sed
join:   clc
        lda #$19
        adc #40
mixed:  sta $fb
        cld
        clc
        lda #$19
        adc #40
clear:  sta $fc
        rts
