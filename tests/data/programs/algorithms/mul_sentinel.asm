// KB snippet maths/8x8-unsigned-multiply-with-sentinel-bit-counter, converted to KickAssembler
// (lower case, label colons, `asl`/`ror` for the accumulator forms, an `rts` after it).
.label RESULT = $fb
.label NUM1 = $fd
.label NUM2 = $fe
BasicUpstart2(start)
start:  lda #$17
        sta NUM1
        lda #$0b
        sta NUM2
        jsr mul
        rts
mul:    lda #$80     // Preload sentinel bit into RESULT
        sta RESULT
        asl          // Initialize RESULT hi byte to 0
        dec NUM1
L1:     lsr NUM2     // Get low bit of NUM2
        bcc L2       // 0 or 1?
        adc NUM1     // If 1, add (NUM1-1)+1
L2:     ror          // "Stairstep" shift (catching carry from add)
        ror RESULT
        bcc L1       // When sentinel falls off into carry, we're done
        sta RESULT+1
        rts
