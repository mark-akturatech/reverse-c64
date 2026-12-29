#importonce
// two_callers_01.prg: module program

*=$0801
.errorif * != $0801, "drift at d:$0801 ($0801)"
// $0801
    BasicUpstart2(sub_080e)             // 10 SYS2062                                $0801
// $080D: one zero byte, left by BasicUpstart2 (the macro goes on at the next byte)

*=$080E
.errorif * != $080E, "drift at c:$080E ($080E)"
// $080E
sub_080e:
    lda #$36                            // $080E: A9 36
    sta R6510                           // $0810: 85 01
    jsr sub_0821                        // $0812: 20 21 08
    lda #$35                            // $0815: A9 35
    sta R6510                           // $0817: 85 01
    jsr sub_0821                        // $0819: 20 21 08
    lda #$37                            // $081C: A9 37
    sta R6510                           // $081E: 85 01
    rts                                 // $0820: 60
.errorif * != $0821, "drift at c:$0821 ($0821)"
// $0821
sub_0821:
    lda R6510                           // $0821: A5 01
    sta $0400                           // $0823: 8D 00 04
    jsr sub_082a                        // $0826: 20 2A 08
    rts                                 // $0829: 60
.errorif * != $082A, "drift at c:$082A ($082A)"
// $082A
sub_082a:
    lda R6510                           // $082A: A5 01
    sta $0401                           // $082C: 8D 01 04
    rts                                 // $082F: 60
