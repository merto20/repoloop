package com.example.billing;

import java.util.List;

/** Calculates invoice totals. */
public class InvoiceCalculator {
    public double sum(List<Double> amounts) {
        return amounts.stream().mapToDouble(Double::doubleValue).sum();
    }
}
